"""UE 5.8 editor-only material migration tool. Run through Execute Python Script.

UI uses a loopback browser page and Python's standard library; Unreal calls run
exclusively on the editor's Slate tick, never on HTTP worker threads.
"""
import builtins
import datetime
import hashlib
import json
import time
import math
import os
from pathlib import Path
import queue
import secrets
import threading
import traceback
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import unreal

MEL = unreal.MaterialEditingLibrary
EAL = unreal.EditorAssetLibrary
ROLES = [
    ("BaseColor", "基础色", "MP_BASE_COLOR", "vector"),
    ("Normal", "法线", "MP_NORMAL", None),
    ("Roughness", "粗糙度", "MP_ROUGHNESS", "scalar"),
    ("Metallic", "金属度", "MP_METALLIC", "scalar"),
    ("Specular", "高光", "MP_SPECULAR", "scalar"),
    ("AO", "环境遮蔽", "MP_AMBIENT_OCCLUSION", "scalar"),
]


def path(obj):
    return obj.get_path_name() if obj else ""


def prop(obj, name, default=None):
    try:
        return obj.get_editor_property(name)
    except Exception:
        return default


def root_material(mat):
    seen = set()
    while isinstance(mat, unreal.MaterialInstanceConstant):
        if path(mat) in seen:
            raise RuntimeError("母材质继承链存在循环")
        seen.add(path(mat))
        mat = mat.get_editor_property("parent")
    if not isinstance(mat, unreal.Material):
        raise RuntimeError("仅支持 Material / MaterialInstanceConstant")
    return mat


def inherits_target(mat, target_path):
    """A saved scene snapshot may have several instance parents above the target."""
    seen = set()
    while mat and path(mat) not in seen:
        key = path(mat)
        if key == target_path:
            return True
        seen.add(key)
        mat = prop(mat, 'parent') if isinstance(mat, unreal.MaterialInstanceConstant) else None
    return False


def names(mat, kind):
    return sorted(str(n) for n in getattr(MEL, "get_" + kind + "_parameter_names")(mat))


def value(mat, kind, name):
    if isinstance(mat, unreal.MaterialInstanceConstant):
        return getattr(MEL, "get_material_instance_" + kind + "_parameter_value")(mat, name)
    return getattr(MEL, "get_material_default_" + kind + "_parameter_value")(mat, name)


def serial_value(kind, val):
    if kind == "texture":
        return path(val)
    if kind == "vector":
        return [val.r, val.g, val.b, val.a]
    return val


def candidate(kind, val, label):
    return {"kind": kind, "value": serial_value(kind, val), "label": label}


def node_candidate(node, source):
    """Read effective instance overrides, not the parent node's default texture."""
    if node is None:
        return None
    cls = node.get_class().get_name()
    param = prop(node, "parameter_name")
    if isinstance(node, unreal.MaterialExpressionTextureSample):
        tex = value(source, "texture", str(param)) if param else prop(node, "texture")
        if tex:
            return candidate("texture", tex, (str(param) + " → " if param else "") + path(tex))
    if cls == "MaterialExpressionScalarParameter":
        return candidate("scalar", value(source, "scalar", str(param)), str(param))
    if cls == "MaterialExpressionVectorParameter":
        return candidate("vector", value(source, "vector", str(param)), str(param))
    if cls == "MaterialExpressionConstant":
        return candidate("scalar", prop(node, "r", 0.0), "Constant")
    if cls in ("MaterialExpressionConstant3Vector", "MaterialExpressionConstant4Vector"):
        return candidate("vector", prop(node, "constant"), "Constant color")
    return None


def compile_material_graph(root):
    """Cache graph topology only. Effective instance values are never shared."""
    graph = {'roles': {}, 'names': {kind: names(root, kind) for kind in ('texture', 'scalar', 'vector', 'static_switch')},
             'used_textures': list(MEL.get_used_textures(root))}
    # Exact engine-owned schema, not an inference from downloaded texture names.
    if path(root) in {
        '/InterchangeAssets/Materials/FBXLegacyPhongSurfaceMaterial.FBXLegacyPhongSurfaceMaterial',
        '/InterchangeAssets/Materials/FBXLegacyLambertSurfaceMaterial.FBXLegacyLambertSurfaceMaterial',
        '/InterchangeAssets/Materials/PhongSurfaceMaterial.PhongSurfaceMaterial',
        '/InterchangeAssets/Materials/LambertSurfaceMaterial.LambertSurfaceMaterial',
    }:
        required = {'DiffuseColorMapWeight', 'NormalMapWeight', 'AmbientOcclusionMapWeight'}
        if required <= set(graph['names']['scalar']) and {'DiffuseColorMap', 'NormalMap', 'AmbientOcclusionMap'} <= set(graph['names']['texture']):
            graph['profile'] = 'interchange_fbx_legacy_phong'
            return graph
    if path(root)=='/InterchangeAssets/Materials/PBRSurfaceMaterial_MR.PBRSurfaceMaterial_MR':
        required={'BaseColorMap','NormalMap','MetallicMap','RoughnessMap','SpecularMap','AmbientOcclusionMap'}
        if required <= set(graph['names']['texture']) and {n+'Weight' for n in required} <= set(graph['names']['scalar']):
            graph['profile']='interchange_pbr_mr'
            return graph
    graph['expression_plans'] = expression_plans(root)
    return graph


def expression_plans(root):
    """Compile bounded, pin-aware plans; retain inactive branches without evaluating them."""
    function_outputs = {}
    def output_name(parent, child):
        result = MEL.get_input_node_output_name_for_material_expression(parent, child)
        if isinstance(result, tuple):
            return str(result[-1])
        return str(result or '')
    def compile_node(node, output='', owner=None, bindings=None, stack=()):
        if node is None:return None
        key=path(node)
        if key in stack or len(stack)>64:return {'op':'error','reason':'材质图循环或嵌套过深'}
        stack=stack+(key,);bindings=bindings or {};cls=node.get_class().get_name()
        def fail(text):return {'op':'error','reason':text}
        if cls=='MaterialExpressionFunctionInput':
            name=str(prop(node,'input_name',''))
            if name in bindings:return bindings[name]
            if prop(node,'use_preview_value_as_default',False):
                v=prop(node,'preview_value');kind=str(prop(node,'input_type',''))
                vals=[v.x,v.y,v.z,v.w]
                return {'op':'literal','value':vals[0] if 'SCALAR' in kind or 'BOOL' in kind else vals[:2] if 'VECTOR2' in kind else vals[:3]}
            return fail('函数输入缺少默认值：'+name)
        if cls=='MaterialExpressionTextureCoordinate':
            return {'op':'uv','uv':(int(prop(node,'coordinate_index',0)),float(prop(node,'u_tiling',1)),float(prop(node,'v_tiling',1)))}
        if cls in ('MaterialExpressionConstant','MaterialExpressionConstant2Vector','MaterialExpressionConstant3Vector','MaterialExpressionConstant4Vector',
                   'MaterialExpressionScalarParameter','MaterialExpressionVectorParameter','MaterialExpressionStaticBoolParameter','MaterialExpressionStaticBool'):
            return {'op':'leaf','node':node,'output':output}
        if isinstance(node,unreal.MaterialExpressionTextureSample) or cls in ('MaterialExpressionTextureObject','MaterialExpressionTextureObjectParameter'):
            if cls in ('MaterialExpressionTextureObject','MaterialExpressionTextureObjectParameter'):
                return {'op':'texture_object','node':node}
        names_in=list(MEL.get_material_expression_input_names(node))
        children=list(MEL.get_inputs_for_material_function_expression(owner,node) if owner else MEL.get_inputs_for_material_expression(root,node))
        connected=[path(n) for n in children if n]
        # The Python API identifies a connection by its node, not pin index. If
        # one node feeds multiple pins with different swizzles, never guess.
        ambiguous={p for p in connected if connected.count(p)>1}
        inputs={str(name): (fail('同一节点连接多个输入，无法可靠确定输出分量') if path(child) in ambiguous else compile_node(child,output_name(node,child),owner,bindings,stack))
                for name,child in zip(names_in,children) if child}
        if cls=='MaterialExpressionMaterialFunctionCall':
            function=prop(node,'material_function')
            if not isinstance(function,getattr(unreal,'MaterialFunction',())):return fail('不支持的材质函数实例或材质层')
            fkey=path(function)
            if fkey not in function_outputs:
                function_outputs[fkey]=[n for n in MEL.get_material_function_expressions(function) if n.get_class().get_name()=='MaterialExpressionFunctionOutput']
            outs=function_outputs[fkey]
            selected=[n for n in outs if str(prop(n,'output_name',''))==output]
            if not selected and len(outs)==1:selected=outs
            if len(selected)!=1:return fail('无法确定材质函数输出：'+output)
            return compile_node(selected[0],'',function,inputs,stack)
        if cls=='MaterialExpressionFunctionOutput':return next(iter(inputs.values()),None)
        if cls in ('MaterialExpressionReroute','MaterialExpressionNamedRerouteUsage'):
            if cls=='MaterialExpressionNamedRerouteUsage':return compile_node(prop(node,'declaration'),output,owner,bindings,stack)
            return next(iter(inputs.values()),None)
        if cls=='MaterialExpressionNamedRerouteDeclaration':return next(iter(inputs.values()),None)
        return {'op':cls,'node':node,'inputs':inputs,'output':output}
    result={}
    checked_roles=ROLES+[('EmissiveColor','自发光','MP_EMISSIVE_COLOR',None),('WorldPositionOffset','顶点偏移','MP_WORLD_POSITION_OFFSET',None)]
    for role, _, enum_name, _ in checked_roles:
        enum = getattr(unreal.MaterialProperty, enum_name)
        direct = MEL.get_material_property_input_node(root, enum)
        output = MEL.get_material_property_input_node_output_name(root, enum) if direct else ''
        if direct is None:
            attrs=MEL.get_material_property_input_node(root,unreal.MaterialProperty.MP_MATERIAL_ATTRIBUTES)
            direct=attrs;output=role if role!='AO' else 'AmbientOcclusion'
        result[role]=compile_node(direct,output)
    return result


def evaluate_expression(plan, source, role):
    """Return a constant or one texture with a known swizzle and multiplier."""
    if plan is None:return None
    op=plan['op'];node=plan.get('node');inputs=plan.get('inputs',{});out=plan.get('output','')
    def evaluate(p):return evaluate_expression(p,source,role)
    def at(name,default=None):return evaluate(inputs[name]) if name in inputs else default
    def constant(v):return {'kind':'vector' if isinstance(v,list) else 'scalar','value':v,'label':'材质图常数'}
    def number(item):
        if item is None or item['kind'] not in ('scalar','vector'):raise RuntimeError('需要常数输入')
        return item['value']
    def channel(item,mask):
        if item is None:return None
        if not mask or str(mask).upper() in ('RGB','RGBA','NONE'):return item
        mask=str(mask).upper()
        if mask not in ('R','G','B','A'):raise RuntimeError('不支持的输出分量：'+mask)
        if item['kind']=='texture':
            previous=item.get('channel','RGB')
            if previous in ('R','G','B','A'):
                if mask!='R':raise RuntimeError('不支持再次选取标量纹理的分量')
                return item
            return dict(item,channel=mask)
        v=number(item)
        return constant(v['RGBA'.index(mask)] if isinstance(v,list) else v)
    def binary(a,b,operation):
        av,bv=number(a),number(b)
        if isinstance(av,list) or isinstance(bv,list):
            length=len(av) if isinstance(av,list) else len(bv)
            aa=av if isinstance(av,list) else [av]*length;bb=bv if isinstance(bv,list) else [bv]*length
            if len(aa)!=len(bb):raise RuntimeError('向量维数不同')
            return constant([operation(x,y) for x,y in zip(aa,bb)])
        return constant(operation(av,bv))
    if op=='error':raise RuntimeError(plan['reason'])
    if op=='literal':return constant(plan['value'])
    if op=='uv':return {'kind':'uv','value':plan['uv']}
    if op=='leaf':
        cls=node.get_class().get_name()
        if cls in ('MaterialExpressionStaticBool','MaterialExpressionStaticBoolParameter'):
            p=prop(node,'parameter_name');return constant(float(value(source,'static_switch',str(p)) if p else prop(node,'value',False)))
        if cls=='MaterialExpressionConstant2Vector':return channel(constant([prop(node,'r',0.),prop(node,'g',0.)]),out)
        return channel(node_candidate(node,source),out)
    if op=='texture_object':
        p=prop(node,'parameter_name');texture=value(source,'texture',str(p)) if p else prop(node,'texture')
        if not texture:raise RuntimeError('纹理对象为空')
        return {'kind':'texture','value':path(texture),'label':str(p or 'Texture'),'channel':'RGB','factor':1.,'uv':(0,1.,1.)}
    if op in ('MaterialExpressionTextureSample','MaterialExpressionTextureSampleParameter2D'):
        texture=at('Tex') or at('TextureObject') or node_candidate(node,source)
        if not texture or texture['kind']!='texture':raise RuntimeError('采样贴图为空')
        uv=at('UVs',{'kind':'uv','value':(0,1.,1.)})
        if uv['kind']!='uv':raise RuntimeError('不支持的贴图 UV 变换')
        return channel(dict(texture,channel='RGB',factor=1.,uv=tuple(uv['value'])),out)
    if op=='MaterialExpressionStaticSwitchParameter':
        enabled=bool(value(source,'static_switch',str(prop(node,'parameter_name'))))
        return at('True' if enabled else 'False')
    if op=='MaterialExpressionStaticSwitch':return at('True' if number(at('Value',constant(prop(node,'default_value',False)))) else 'False')
    if op=='MaterialExpressionLinearInterpolate':
        alpha=number(at('Alpha',constant(float(prop(node,'const_alpha',.5)))))
        if not isinstance(alpha,list) and math.isclose(alpha,0.,abs_tol=1e-6):return at('A',constant(float(prop(node,'const_a',0.))))
        if not isinstance(alpha,list) and math.isclose(alpha,1.,abs_tol=1e-6):return at('B',constant(float(prop(node,'const_b',1.))))
        a=at('A',constant(float(prop(node,'const_a',0.))));b=at('B',constant(float(prop(node,'const_b',1.))))
        return binary(a,b,lambda x,y:x+(y-x)*alpha)
    if op in ('MaterialExpressionMakeMaterialAttributes','MaterialExpressionSetMaterialAttributes'):
        name=out or ('AmbientOcclusion' if role=='AO' else role)
        aliases={'BaseColor':['BaseColor','Base Color'],'AO':['AmbientOcclusion','Ambient Occlusion']}
        for pin in aliases.get(role,[name]):
            if pin in inputs:return at(pin)
        return at('MaterialAttributes') if op.endswith('SetMaterialAttributes') else None
    if op=='MaterialExpressionBreakMaterialAttributes':
        p=next(iter(inputs.values()),None)
        if p is None:return None
        return evaluate_expression(dict(p,output=out or ('AmbientOcclusion' if role=='AO' else role)),source,role)
    if op=='MaterialExpressionComponentMask':
        mask=''.join(c for c in 'RGBA' if prop(node,c.lower(),False))
        item=at('Input') if 'Input' in inputs else evaluate(next(iter(inputs.values()),None))
        return channel(item,mask)
    if op in ('MaterialExpressionMultiply','MaterialExpressionAdd','MaterialExpressionSubtract','MaterialExpressionDivide'):
        a=at('A',constant(float(prop(node,'const_a',0. if op.endswith(('Add','Subtract')) else 1.))))
        b=at('B',constant(float(prop(node,'const_b',0. if op.endswith(('Add','Subtract')) else 1.))))
        if op=='MaterialExpressionMultiply' and (a['kind']=='texture' or b['kind']=='texture'):
            texture,factor=(a,b) if a['kind']=='texture' else (b,a)
            f=number(factor);old=texture.get('factor',1.)
            return dict(texture,factor=number(binary(constant(old),constant(f),lambda x,y:x*y)))
        return binary(a,b,{'MaterialExpressionMultiply':lambda x,y:x*y,'MaterialExpressionAdd':lambda x,y:x+y,
                           'MaterialExpressionSubtract':lambda x,y:x-y,'MaterialExpressionDivide':lambda x,y:x/y}[op])
    if op=='MaterialExpressionOneMinus':
        v=next((evaluate(p) for p in inputs.values()),None)
        if v and v['kind']=='texture':
            if v.get('invert'):raise RuntimeError('不支持嵌套反相纹理')
            return dict(v,invert=True)
        return binary(constant(1.),v,lambda x,y:x-y)
    raise RuntimeError('暂不支持的材质节点：'+op)


def inspect_fbx_phong(source, root, graph):
    """Read the effective FBX map weights; disabled fallback maps are not source maps.

    Phong specular/shininess maps are not interchangeable with scalar PBR maps.
    Keep those branches unconverted rather than guessing a channel or baking.
    """
    scalar_names = set(graph['names']['scalar'])
    texture_names = set(graph['names']['texture'])
    if 'bHasBump' in graph['names'].get('static_switch',[]) and value(source, 'static_switch', 'bHasBump'):
        raise RuntimeError('材质启用了高度凹凸，不能直接作为法线贴图迁移，已保留原材质')
    pool = []
    channels = {role: {'suggested': -1, 'candidates': [], 'note': '未使用贴图，继承目标母材质参数'}
                for role, _, _, _ in ROLES}

    def scalar(name, default=0.0):
        result = float(value(source, 'scalar', name)) if name in scalar_names else default
        if not math.isfinite(result):
            raise RuntimeError('FBX 材质参数不是有限数值：' + name)
        return result

    def select(role, kind, current, label):
        index = len(pool)
        pool.append(candidate(kind, current, label))
        channels[role] = {'suggested': index, 'candidates': [index], 'note': label}

    for name in ('SpecularColorMapWeight', 'ShininessMapWeight', 'AmbientColorMapWeight',
                 'EmissiveColorMapWeight', 'OpacityMapWeight', 'OpacityMaskMapWeight'):
        if not math.isclose(scalar(name), 0.0, abs_tol=1e-6):
            raise RuntimeError('FBX 的 ' + name + ' 分支不能直接对应六个 PBR 通道，已保留原材质')
    if not math.isclose(scalar('Opacity', 1.0), 1.0, abs_tol=1e-6):
        raise RuntimeError('FBX 含透明度，六通道替换不能保留透明效果，已保留原材质')
    if 'EmissiveColor' in graph['names']['vector']:
        emissive = serial_value('vector', value(source, 'vector', 'EmissiveColor'))
        if any(abs(v) > 1e-6 for v in emissive[:3]):
            raise RuntimeError('FBX 含自发光，六通道替换不能保留自发光效果，已保留原材质')

    is_pbr=graph['profile']=='interchange_pbr_mr'
    role_maps=[('BaseColor','BaseColorMap' if is_pbr else 'DiffuseColorMap'),('Normal','NormalMap'),('AO','AmbientOcclusionMap')]
    if is_pbr:role_maps.extend((role,role+'Map') for role in ('Roughness','Metallic','Specular'))
    for role, parameter in role_maps:
        weight = scalar(parameter + 'Weight')
        if math.isclose(weight, 0.0, abs_tol=1e-6):
            if role == 'BaseColor':
                color = value(source, 'vector', 'BaseColor' if is_pbr else 'DiffuseColor')
                select(role, 'vector', unreal.LinearColor(color.r, color.g, color.b, 1.0), ('PBR BaseColor' if is_pbr else 'FBX DiffuseColor')+'（纯色）')
            elif role == 'AO':
                select(role, 'scalar', scalar('AmbientOcclusion', 1.0), 'FBX AmbientOcclusion（常数）')
            elif role in ('Roughness','Metallic','Specular'):
                select(role,'scalar',scalar(role),'PBR '+role+'（常数）')
            continue
        if not math.isclose(weight, 1.0, abs_tol=1e-6):
            raise RuntimeError('FBX 的 ' + parameter + ' 使用部分混合权重，不能直接迁移，已保留原材质')
        if parameter not in texture_names:
            raise RuntimeError('FBX 已启用但缺少贴图参数：' + parameter)
        texture = value(source, 'texture', parameter)
        if not texture:
            raise RuntimeError('FBX 已启用但贴图为空：' + parameter)
        for axis in ('U', 'V'):
            if not math.isclose(scalar(parameter + 'Tiling' + axis, 1.0), 1.0, abs_tol=1e-6):
                raise RuntimeError('FBX 的 ' + parameter + ' 有独立 UV 平铺，需先统一 UV，已保留原材质')
        select(role, 'texture', texture, 'FBX ' + parameter + '（权重 1）')
    return {'source': path(source), 'parent': path(root), 'pool': pool, 'channels': channels,
            'profile': graph['profile']}


def inspect_material(source, root, graph=None):
    blend=prop(root,'blend_mode')
    overrides=prop(source,'base_property_overrides')
    if overrides and prop(overrides,'override_blend_mode',False):blend=prop(overrides,'blend_mode',blend)
    if blend is not None and blend != unreal.BlendMode.BLEND_OPAQUE:
        raise RuntimeError('透明或裁切材质需要对应母材质，六通道替换已保留原材质')
    shading=prop(root,'shading_model')
    if shading is not None and shading != unreal.MaterialShadingModel.MSM_DEFAULT_LIT:
        raise RuntimeError('特殊着色模型需要对应母材质，已保留原材质')
    graph = compile_material_graph(root) if graph is None else graph
    if graph.get('profile') in ('interchange_fbx_legacy_phong','interchange_pbr_mr'):
        return inspect_fbx_phong(source, root, graph)
    pool, keys = [], {}
    for role in ('EmissiveColor','WorldPositionOffset'):
        extra=evaluate_expression(graph['expression_plans'].get(role),source,role)
        if extra:
            v=extra['value'];v=v[:3] if isinstance(v,list) else [v]
            if extra['kind'] not in ('scalar','vector') or any(not math.isfinite(x) or abs(x)>1e-6 for x in v):
                raise RuntimeError(role+' 超出六通道替换范围，已保留原材质')

    def add(item):
        key = json.dumps(item, sort_keys=True)
        if key not in keys:
            keys[key] = len(pool)
            pool.append(item)
        return keys[key]

    channels = {}
    for role, _, _, _ in ROLES:
        item = evaluate_expression(graph['expression_plans'][role], source, role)
        entry = {'suggested': -1, 'candidates': [], 'note': '未连接，继承目标母材质'}
        if item:
            if item['kind'] in ('scalar','vector'):
                constants=item['value'] if isinstance(item['value'],list) else [item['value']]
                if any(not math.isfinite(float(x)) for x in constants):raise RuntimeError('材质包含非有限参数')
            if item['kind']=='texture':
                if tuple(item.get('uv',(0,1.,1.))) != (0,1.,1.):
                    raise RuntimeError(role+' 使用独立 UV，已保留原材质')
                if item.get('invert') or item.get('channel','RGB') not in ('RGB','R') or (role in ('BaseColor','Normal') and item.get('channel','RGB')!='RGB'):
                    raise RuntimeError(role+' 使用打包分量或反相，需要拆图或匹配的母材质，已保留原材质')
                factor=item.get('factor',1.)
                components=factor if isinstance(factor,list) else [factor]*3
                if any(not math.isfinite(float(x)) for x in components):raise RuntimeError('材质包含非有限参数')
                if role!='BaseColor' and any(not math.isclose(x,1.,abs_tol=1e-6) for x in components[:3]):
                    raise RuntimeError(role+' 有额外强度运算，已保留原材质')
            elif item['kind']=='vector':
                v=item['value']
                if role=='BaseColor':item=dict(item,value=(v+[1.]*4)[:3]+[1.])
                elif role=='Normal':
                    if v[:3]!=[0.,0.,1.]:raise RuntimeError('法线不是默认平面法线，已保留原材质')
                    item=None
                else:item=dict(item,kind='scalar',value=v[0])
            if item:
                idx=add(item);entry={'suggested':idx,'candidates':[idx],'note':item.get('label','材质图连接')}
        channels[role] = entry
    return {'source': path(source), 'parent': path(root), 'pool': pool, 'channels': channels}




def game_folder(text):
    text = text.strip().rstrip("/")
    if not text.startswith("/Game/") or any(c in text for c in ("..", "\\", ".", ":")):
        raise RuntimeError("请填写 /Game/ 下的具体目录，例如 /Game/Datasmith/Room；不能填 /Game 根目录")
    return text


def normalized_parameter(text):
    return ''.join(c for c in text.lower() if c.isalnum())


def find_parameter(parameters, aliases):
    # Priority is explicit so 'Roughness_Base' wins over auxiliary controls.
    for alias in aliases:
        found = [p for p in parameters if normalized_parameter(p) == normalized_parameter(alias)]
        if len(found) == 1:
            return found[0]
    return None


def pbr_auto_bindings(record, target, bindings, parameter_names):
    """Keep basic constants and route recognized per-channel map switches.

    All controls not explicitly mapped remain inherited from the user's parent.
    Never choose a texture based on its asset or parameter name.
    """
    scalar_aliases = {
        'Roughness': ['Roughness_Base', 'Roughness'],
        'Metallic': ['Metallic_Base', 'Metallic', 'Metalness'],
        'Specular': ['Specular'],
        'AO': ['AO', 'AmbientOcclusion'],
    }
    vector_aliases = {'BaseColor': ['BaseColor_Tint', 'BaseColor', 'Base_Color', 'Diffuse_Color', 'Color']}
    switch_aliases = {
        'BaseColor': ['Use_BaseColor_Texture', 'Use_BaseColor_Map', 'Use_Albedo_Map'],
        'Normal': ['Use_Normal_Map', 'Use_Normal_Texture'],
        'Roughness': ['Use_Roughness_Map', 'Use_Roughness_Texture'],
        'Metallic': ['Use_Metallic_Map', 'Use_Metallic_Texture'],
        'Specular': ['Use_Specular_Map', 'Use_Specular_Texture'],
        'AO': ['Use_AO_Map', 'Use_AO_Texture'],
    }
    writes = []
    mapped = {b.get('role'): b for b in bindings if b['kind'] == 'texture'}
    pool = record['pool']
    if not mapped and any(item['kind'] == 'texture' for item in pool):
        raise RuntimeError(record['source'] + '：源材质包含无法自动对应的通道或分支，本次保留原材质。')
    for role, label, _, _ in ROLES:
        channel = record['channels'].get(role, {})
        idx = channel.get('suggested', -1)
        item = pool[idx] if 0 <= idx < len(pool) else None
        source_textures = [pool[i] for i in channel.get('candidates', []) if pool[i]['kind'] == 'texture']
        has_map = role in mapped
        if has_map and item and role=='BaseColor':
            factor=item.get('factor',1.)
            components=factor if isinstance(factor,list) else [factor]*3
            if any(not math.isclose(x,1.,abs_tol=1e-6) for x in components[:3]):
                parameter=find_parameter(parameter_names.get('vector',[]),vector_aliases['BaseColor'])
                if not parameter:raise RuntimeError('基础色贴图有乘色，需要目标母材质提供 BaseColor_Tint 参数')
                writes.append(('vector',parameter,components[:3]+[1.]))
        if source_textures and not has_map:
            raise RuntimeError(record['source'] + '：' + label + '通道存在无法自动对应的贴图连接，本次保留原材质。')
        if item and not has_map:
            kind = item['kind']
            aliases = scalar_aliases.get(role, []) if kind == 'scalar' else vector_aliases.get(role, []) if kind == 'vector' else []
            param = find_parameter(parameter_names.get(kind, []), aliases)
            if param:
                writes.append((kind, param, item['value']))
            elif role == 'BaseColor' and kind == 'vector':
                raise RuntimeError(record['source'] + '：纯色基础色需要目标母材质提供 BaseColor_Tint / BaseColor 向量参数，避免转换后变白。')
        switch = find_parameter(parameter_names['static_switch'], switch_aliases.get(role, []))
        if switch:
            writes.append(('static_switch', switch, has_map))
    # This edition maps separate channels; packed mode must not override them.
    packed_switch = find_parameter(parameter_names['static_switch'], ['Use_Packed_ORM'])
    if packed_switch:
        writes.append(('static_switch', packed_switch, False))
    return writes


class Tool:
    def __init__(self):
        self.html = INTERFACE.encode("utf-8")
        self.token = secrets.token_urlsafe(32)
        self.requests = queue.Queue()
        self.jobs = {}
        self.lock = threading.Lock()
        self.active = None
        self.plan = None
        self.last_manifest = None
        self.callback = None
        self.server = None
        self.asset_cache = {}
        self.scan_stats = {}
        self.in_tick = False

    def start(self):
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def send(self, code, data, content_type="application/json; charset=utf-8"):
                if not isinstance(data, bytes):
                    data = json.dumps(data, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                self.wfile.write(data)

            def authenticated(self):
                return secrets.compare_digest(self.headers.get("X-Tool-Token", ""), owner.token)

            def do_GET(self):
                url = urllib.parse.urlsplit(self.path)
                if url.path == "/":
                    self.send(200, owner.html, "text/html; charset=utf-8")
                elif url.path.startswith("/job/") and self.authenticated():
                    with owner.lock:
                        job = dict(owner.jobs.get(url.path[5:], {"state": "error", "error": "任务不存在"}))
                    self.send(200, job)
                else:
                    self.send(403, {"error": "Forbidden"})

            def do_POST(self):
                expected = "http://127.0.0.1:" + str(owner.server.server_port)
                if not self.authenticated() or self.headers.get("Origin", expected) != expected:
                    self.send(403, {"error": "Forbidden"})
                    return
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    if length > 8_000_000:
                        raise ValueError("请求过大")
                    payload = json.loads(self.rfile.read(length))
                    action = self.path.removeprefix("/api/")
                    if action not in ("target", "auto", "settings"):
                        raise ValueError("未知操作")
                    job_id = secrets.token_hex(8)
                    with owner.lock:
                        owner.jobs[job_id] = {"state": "queued"}
                    owner.requests.put((job_id, action, payload))
                    self.send(202, {"job": job_id})
                except Exception as exc:
                    self.send(400, {"error": str(exc)})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.callback = unreal.register_slate_post_tick_callback(self.tick)
        url = "http://127.0.0.1:{}/#{}".format(self.server.server_port, self.token)
        webbrowser.open(url)
        unreal.log("Datasmith 材质工具已启动：" + url)

    def stop(self):
        if self.callback is not None:
            unreal.unregister_slate_post_tick_callback(self.callback)
            self.callback = None
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.server = None

    def status(self, job_id, **fields):
        with self.lock:
            self.jobs[job_id].update(fields)

    def tick(self, delta):
        # UE may pump Slate again while SaveAsset / modal dialogs are active.
        # Keep the generator exclusively owned until this invocation returns.
        if self.in_tick:
            return
        self.in_tick = True
        try:
            self.advance(delta)
        finally:
            self.in_tick = False

    def advance(self, delta):
        if self.active is None:
            try:
                job_id, action, data = self.requests.get_nowait()
            except queue.Empty:
                return
            self.active = (job_id, self.dispatch(action, data))
            self.status(job_id, state="running")
        job_id, operation = self.active
        try:
            message = next(operation)
            self.status(job_id, message=message)
        except StopIteration as result:
            self.status(job_id, state="done", result=result.value)
            self.active = None
        except Exception as exc:
            unreal.log_error(traceback.format_exc())
            self.status(job_id, state="error", error=str(exc))
            self.active = None

    def dispatch(self, action, data):
        if action == "target":
            selected = unreal.EditorUtilityLibrary.get_selected_assets()
            valid = [a for a in selected if isinstance(a, (unreal.Material, unreal.MaterialInstanceConstant))]
            requested_path = data.get("path", "").strip()
            mat = EAL.load_asset(requested_path) if requested_path else valid[0] if len(valid) == 1 else None
            if not isinstance(mat, (unreal.Material, unreal.MaterialInstanceConstant)):
                raise RuntimeError("请在内容浏览器中只选中一个目标母材质，或输入有效资产路径")
            return {"path": path(mat), "parameters": {k: names(mat, k) for k in ("texture", "scalar", "vector", "static_switch")}}
        if action == "settings":
            return self.settings()
        if action == "auto":
            return (yield from self.auto_replace(data))
        if action == "scan":
            return (yield from self.scan(data))
        if action == "apply":
            return (yield from self.apply(data))

    def settings(self):
        directory = Path(unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_saved_dir())) / 'DatasmithMaterialTool'
        preference = directory / 'auto_preferences.json'
        if preference.exists():
            try:
                return json.loads(preference.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                pass
        # Reuse the mother material from this tool's latest completed run.
        for filename in sorted(directory.glob('*.json'), reverse=True):
            try:
                report = json.loads(filename.read_text(encoding='utf-8'))
                if report.get('status') == 'done_unsaved_assignments' and report.get('target'):
                    return {'target': report['target']}
            except (OSError, ValueError):
                continue
        return {'target': ''}

    def _auto_replace_impl(self, data):
        target = EAL.load_asset(data.get('target', '').strip())
        if not isinstance(target, (unreal.Material, unreal.MaterialInstanceConstant)):
            raise RuntimeError('请先选择母材质')
        parameter_names = {k: names(target, k) for k in ('texture', 'scalar', 'vector', 'static_switch')}
        aliases = {
            'BaseColor': ['T_BaseColor', 'BaseColorTexture', 'BaseColor', 'Base_Color', 'Albedo', 'Diffuse'],
            'Normal': ['T_Normal', 'NormalTexture', 'NormalMap', 'Normal'],
            'Roughness': ['T_Roughness', 'RoughnessTexture', 'RoughnessMap', 'Roughness'],
            'Metallic': ['T_Metallic', 'MetallicTexture', 'MetallicMap', 'Metallic', 'Metalness'],
            'AO': ['T_AO', 'AOTexture', 'AO', 'AmbientOcclusion'],
            'Specular': ['T_Specular', 'SpecularTexture', 'SpecularMap', 'Specular'],
        }
        mapping = {role: find_parameter(parameter_names['texture'], choices) for role, choices in aliases.items()}
        scope = data.get('scope', 'assets')
        if scope not in ('actors', 'assets'):
            raise RuntimeError('未知替换位置')
        scan = yield from self.scan({'scope': scope, 'skip_parent': path(target)})
        materials, skipped, already = [], [], []
        for record in scan['materials']:
            source = EAL.load_asset(record['source'])
            if inherits_target(source, path(target)):
                already.append(record['source'])
                continue
            try:
                if record.get('error'):
                    raise RuntimeError(record['error'])
                bindings = []
                for role, label, _, _ in ROLES:
                    channel = record['channels'].get(role, {})
                    idx = channel.get('suggested', -1)
                    item = record['pool'][idx] if idx >= 0 else None
                    if not item or item['kind'] != 'texture':
                        continue
                    if not mapping[role]:
                        raise RuntimeError('母材质缺少可识别的' + label + '贴图参数')
                    # R/G/B/A outputs are not preselected by the graph scanner.
                    # Only recognized direct connections are accepted automatically.
                    bindings.append({'role': role, 'kind': 'texture', 'target': mapping[role], 'value': item['value']})
                pbr_auto_bindings(record, target, bindings, parameter_names)
                materials.append({'source': record['source'], 'reviewed': True, 'bindings': bindings})
            except Exception as exc:
                skipped.append({'source': record['source'], 'reason': str(exc)})
        directory = Path(unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_saved_dir())) / 'DatasmithMaterialTool'
        directory.mkdir(parents=True, exist_ok=True)
        (directory / 'auto_preferences.json').write_text(json.dumps({'target': path(target)}, ensure_ascii=False), encoding='utf-8')
        if not materials:
            return {'created': 0, 'replaced': 0, 'textures': 0, 'skipped': skipped, 'already': len(already), 'scope': scope}
        result = yield from self.apply({'scan_id': scan['id'], 'target': path(target), 'output': '/Game/ConvertedMaterials', 'materials': materials})
        result['skipped'] = skipped
        result['already'] = len(already)
        result['scope'] = scope
        return result

    def scan(self, data):
        slots, sources = [], {}
        scope = data.get("scope", "actors")
        if scope == "actors":
            actors = unreal.get_editor_subsystem(unreal.EditorActorSubsystem).get_selected_level_actors()
            pending, actors, seen = list(actors), [], set()
            while pending:
                actor = pending.pop()
                if path(actor) in seen:
                    continue
                seen.add(path(actor))
                actors.append(actor)
                pending.extend(actor.get_attached_actors())

            for actor in actors:
                for comp in actor.get_components_by_class(unreal.StaticMeshComponent):
                    for index in range(comp.get_num_materials()):
                        mat = comp.get_material(index)
                        if isinstance(mat, (unreal.Material, unreal.MaterialInstanceConstant)):
                            slots.append({"kind": "component", "owner": path(comp), "index": index,
                                          "source": path(mat), "overrides": list(comp.get_editor_property("override_materials"))})
                            sources[path(mat)] = mat
            if not slots:
                raise RuntimeError("选中的 Actor 没有静态网格材质槽。Datasmith 根 Actor 的子项需一并选中。")
        elif scope == 'assets':
            meshes = {path(asset): asset for asset in unreal.EditorUtilityLibrary.get_selected_assets()
                      if isinstance(asset, unreal.StaticMesh)}
            selection_source = '内容浏览器'
            if not meshes:
                selection_source = '世界大纲'
                pending = list(unreal.get_editor_subsystem(unreal.EditorActorSubsystem).get_selected_level_actors())
                seen = set()
                while pending:
                    actor = pending.pop()
                    if path(actor) in seen:
                        continue
                    seen.add(path(actor))
                    pending.extend(actor.get_attached_actors())
                    for comp in actor.get_components_by_class(unreal.StaticMeshComponent):
                        mesh = prop(comp, 'static_mesh')
                        if mesh:
                            meshes[path(mesh)] = mesh
            if not meshes:
                raise RuntimeError('请在内容浏览器选中静态网格模型，或在世界大纲选中使用静态网格的模型')
            for mesh in meshes.values():
                for index, material_slot in enumerate(mesh.get_editor_property('static_materials')):
                    mat = material_slot.material_interface
                    if isinstance(mat, (unreal.Material, unreal.MaterialInstanceConstant)):
                        slots.append({'kind': 'mesh', 'owner': path(mesh), 'index': index, 'source': path(mat)})
                        sources[path(mat)] = mat
                yield '读取模型资产材质槽：' + mesh.get_name()
            if not slots:
                raise RuntimeError('选中的模型资产没有可处理的材质槽')

        else:
            raise RuntimeError("未知扫描范围")
        records, groups, already_count = [], {}, 0
        skip_parent = data.get('skip_parent', '')
        for source in sources.values():
            if skip_parent and inherits_target(source, skip_parent):
                records.append({'source': path(source), 'parent': skip_parent, 'pool': [], 'channels': {}, 'error': ''})
                already_count += 1
                continue
            try:
                root = root_material(source)
                groups.setdefault(path(root), {'root': root, 'sources': []})['sources'].append(source)
            except Exception as exc:
                records.append({'source': path(source), 'parent': '', 'pool': [], 'channels': {}, 'error': str(exc)})
        processed = 0
        slice_started = time.perf_counter()
        for root_index, group in enumerate(groups.values()):
            root = group['root']
            # UE 5.8 implementation reads the expression graph directly.
            # No material editor, preview scene or per-root Slate wait is needed.
            try:
                graph = compile_material_graph(root)
                graph_error = ''
            except Exception as exc:
                graph = None
                graph_error = str(exc)
            for source in group['sources']:
                try:
                    if graph_error:
                        raise RuntimeError(graph_error)
                    record = inspect_material(source, root, graph)
                    record['error'] = ''
                except Exception as exc:
                    record = {'source': path(source), 'parent': path(root), 'pool': [], 'channels': {}, 'error': str(exc)}
                records.append(record)
                processed += 1
                if time.perf_counter() - slice_started >= .06:
                    yield '直接读取材质 {}/{}（原母材质 {}/{}，不打开编辑器）'.format(processed, len(sources) - already_count, root_index + 1, len(groups))
                    slice_started = time.perf_counter()
        self.scan_stats = {'source_materials': len(sources), 'root_graphs': len(groups), 'skipped_before_graph': already_count}
        scan_id = secrets.token_hex(12)
        self.plan = {'id': scan_id, 'slots': slots, 'records': {r['source']: r for r in records}, 'scope': scope}
        return {'id': scan_id, 'materials': records, 'slot_count': len(slots), 'scope': scope}


    def set_parameter(self, instance, kind, name, val):
        if kind == 'texture':
            if val not in self.asset_cache:
                self.asset_cache[val] = EAL.load_asset(val)
            val = self.asset_cache[val]
            if not isinstance(val, unreal.Texture):
                raise RuntimeError('贴图不存在：' + name)
        elif kind == 'vector':
            val = unreal.LinearColor(*val)
        if self.parameter_matches(instance, kind, name, val):
            return
        setter = getattr(MEL, 'set_material_instance_' + kind + '_parameter_value')
        if kind == 'static_switch':
            setter(instance, name, val, update_material_instance=False)
        else:
            setter(instance, name, val)
            if not self.parameter_matches(instance, kind, name, val):
                raise RuntimeError('参数回读校验失败：' + kind + ' / ' + name)

    def parameter_matches(self, instance, kind, name, desired):
        actual = value(instance, kind, name)
        if kind == 'texture':
            return path(actual) == path(desired)
        if kind == 'vector':
            return all(math.isclose(a, b, rel_tol=1e-5, abs_tol=1e-6)
                       for a, b in zip(serial_value(kind, actual), serial_value(kind, desired)))
        if kind == 'scalar':
            return math.isclose(actual, desired, rel_tol=1e-5, abs_tol=1e-6)
        return actual == desired

    def verify_static_switches(self, instance, writes):
        for kind, name, desired in writes:
            if kind == 'static_switch' and not self.parameter_matches(instance, kind, name, desired):
                raise RuntimeError('静态开关回读校验失败：' + name)

    def auto_replace(self, data):
        started = time.perf_counter()
        self.asset_cache = {}
        self.scan_stats = {}
        result = yield from self._auto_replace_impl(data)
        result['elapsed_seconds'] = round(time.perf_counter() - started, 2)
        result['analysis'] = self.scan_stats
        return result



    def manifest_path(self):
        directory = Path(unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_saved_dir())) / "DatasmithMaterialTool"
        directory.mkdir(parents=True, exist_ok=True)
        return directory / (datetime.datetime.now().strftime("%Y%m%d_%H%M%S_") + secrets.token_hex(3) + ".json")

    def persist(self, report):
        destination = Path(report["manifest"])
        temporary = destination.with_suffix(".tmp")
        temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        for attempt in range(6):
            try:
                os.replace(str(temporary), str(destination))
                return
            except OSError as exc:
                if getattr(exc, 'winerror', None) not in (5, 32, 33) or attempt == 5:
                    raise
                time.sleep(.01 * (2 ** attempt))

    def apply(self, data):
        if not self.plan or data.get("scan_id") != self.plan["id"]:
            raise RuntimeError("扫描结果已失效，请重新扫描")
        target = EAL.load_asset(data.get("target", ""))
        if not isinstance(target, (unreal.Material, unreal.MaterialInstanceConstant)):
            raise RuntimeError("目标母材质无效")
        output = game_folder(data.get("output", "/Game/ConvertedMaterials"))
        selected = data.get("materials", [])
        if not selected:
            raise RuntimeError("请至少勾选一个材质")
        valid_names = {k: set(names(target, k)) for k in ("texture", "scalar", "vector", "static_switch")}
        prepared = []
        for row in selected:
            source_path = row["source"]
            if source_path not in self.plan["records"]:
                raise RuntimeError("材质不在当前扫描结果中")
            if source_path == path(target):
                raise RuntimeError("目标母材质本身不能作为待转换材质")
            if not row.get("reviewed"):
                raise RuntimeError("请先核对并勾选材质：" + source_path)
            writes, used = [], set()
            for binding in row.get("bindings", []):
                kind, param = binding["kind"], binding["target"]
                if kind not in valid_names or param not in valid_names[kind]:
                    raise RuntimeError("目标参数无效：" + param)
                if (kind, param) in used:
                    raise RuntimeError("同一材质的多个通道写入同一目标参数：" + param)
                used.add((kind, param))
                writes.append((kind, param, binding["value"]))
            record = self.plan["records"][source_path]
            if record.get("error"):
                raise RuntimeError("原材质读取失败，请重新扫描：" + record["error"])
            writes.extend(pbr_auto_bindings(record, target, row.get("bindings", []), valid_names))
            for param, val in data.get("switches", {}).items():
                if param not in valid_names["static_switch"]:
                    raise RuntimeError("静态开关不存在：" + param)
                writes.append(("static_switch", param, bool(val)))
            prepared.append((source_path, writes))
        # Preflight every captured reference before creating assets.
        sources = {s for s, _ in prepared}
        eligible = [s for s in self.plan["slots"] if s["source"] in sources]
        owners = {}
        for slot in eligible:
            owner = unreal.load_object(None, slot["owner"])
            if not owner or path(owner.get_material(slot["index"])) != slot["source"]:
                raise RuntimeError("扫描后材质槽已变化，请重新扫描：" + slot["owner"])
            owners[slot["owner"]] = owner
        report = {"version": 1, "target": path(target), "generated": {}, "changes": [], "errors": [],
                  "status": "creating", "manifest": str(self.manifest_path())}
        self.last_manifest = report["manifest"]
        self.persist(report)
        tools = unreal.AssetToolsHelpers.get_asset_tools()
        converted = {}
        try:
            for item_index, (source_path, writes) in enumerate(prepared):
                if item_index % 16 == 0:
                    self.persist(report)
                    yield '批量创建材质实例 {}/{}'.format(item_index + 1, len(prepared))
                source = EAL.load_asset(source_path)
                short = hashlib.sha1(source_path.encode("utf-8")).hexdigest()[:8]
                package_name, asset_name = tools.create_unique_asset_name(output + "/MI_" + source.get_name() + "_" + short, "")
                folder = package_name.rsplit("/", 1)[0]
                instance = tools.create_asset(asset_name, folder, unreal.MaterialInstanceConstant, unreal.MaterialInstanceConstantFactoryNew())
                if not instance:
                    raise RuntimeError("无法创建实例：" + package_name)
                report["generated"][source_path] = path(instance)
                MEL.set_material_instance_parent(instance, target)
                for kind, param, val in writes:
                    self.set_parameter(instance, kind, param, val)
                MEL.update_material_instance(instance)
                self.verify_static_switches(instance, writes)
                converted[source_path] = instance
            report['status'] = 'saving_instances'
            self.persist(report)
            instances = list(converted.values())
            for offset in range(0, len(instances), 128):
                yield '批量保存材质实例 {}/{}'.format(min(offset + 128, len(instances)), len(instances))
                if not EAL.save_loaded_assets(instances[offset:offset + 128], only_if_is_dirty=True):
                    raise RuntimeError('批量保存新材质实例失败，尚未替换模型引用')
            report["status"] = "assigning"
            # Asset creation yields to the editor. Check again before any assignment.
            for slot in eligible:
                owner = owners[slot["owner"]]
                if path(owner.get_material(slot["index"])) != slot["source"]:
                    raise RuntimeError("创建实例期间材质槽已变化，未开始替换：" + slot["owner"])
                record = {k: slot[k] for k in ("kind", "owner", "index", "source")}
                record["replacement"] = path(converted[slot["source"]])
                if slot["kind"] == "component":
                    record["overrides"] = [path(m) for m in slot["overrides"]]
                report["changes"].append(record)
            # Write the whole plan once. Recovery accepts original as well as new
            # references, so interrupted writes are safe without O(n²) journal I/O.
            self.persist(report)
            # A transaction is kept within one editor tick; never across generator yields.
            with unreal.ScopedEditorTransaction("Datasmith batch material replacement"):
                for slot in eligible:
                    owner = owners[slot["owner"]]
                    owner.modify()
                    replacement = converted[slot["source"]]
                    owner.set_material(slot["index"], replacement)
                    if path(owner.get_material(slot["index"])) != path(replacement):
                        raise RuntimeError("材质槽写入校验失败：" + slot["owner"])
            report["status"] = "done_unsaved_assignments"
            self.persist(report)
        except Exception as exc:
            report["errors"].append(str(exc))
            report["status"] = "partial_failure"
            self.persist(report)
            raise RuntimeError(str(exc) + "\n原材质仍保留；执行进度报告：" + report["manifest"])
        # Invalidate application to this snapshot; prevents stale repeated replacements.
        self.plan = None
        return {"textures": sum(1 for _, writes in prepared for kind, _, _ in writes if kind == "texture"), "created": len(converted), "replaced": len(eligible), "manifest": report["manifest"],
                "message": "替换完成。新实例已保存；模型/关卡引用尚未保存，请检查效果后在 UE 中保存。"}



def launch():
    old = getattr(builtins, "_datasmith_material_tool", None)
    if old:
        old.stop()
    tool = Tool()
    builtins._datasmith_material_tool = tool
    tool.start()
    return tool


