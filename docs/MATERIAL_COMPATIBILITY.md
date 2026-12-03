# 材质兼容范围 · 0.1.2

兼容性由实际材质连接和目标母材质的参数决定。木材、金属、塑料、石材、混凝土、砖墙、瓷砖、普通涂漆、普通不透明布料，通常都能采用基础色、法线、粗糙度、金属度、Specular、AO 六通道。名称相同的素材也可能采用不同网络，不能保证任意下载素材直接转换。

| 来源或连接 | 当前处理 |
|---|---|
| UE Interchange FBX Legacy Phong / Legacy Lambert | 按启用权重读取基础色、法线、AO；支持纯色，禁用默认图不迁移 |
| UE Interchange Lambert / Phong | 同上；启用高度凹凸、光泽或彩色高光贴图时保留原材质 |
| UE Interchange PBR Metallic/Roughness 模板 | 按权重读取六通道的独立贴图；支持基础色及粗糙度、金属度、Specular 常数 |
| 普通 Material / MaterialInstanceConstant | 读取当前实例有效参数，支持直接采样、常数、转接、静态开关、Lerp 权重 0/1 |
| 基础色贴图乘颜色/常数 | 迁移贴图，并写入目标可识别的 BaseColor_Tint 等颜色参数；缺参数则跳过 |
| 简单 MaterialFunction、Make/Break Material Attributes | 在可可靠识别输入输出、只需一个纹理或常数时解析；非所有函数都支持 |
| Datasmith / Max / V-Ray / Corona / Blender 导入 | 取决于导入后实际生成的 UE 网络；符合上列连接才转换，不按 DCC 或材质名宣称全兼容 |
| glTF/GLB、Megascans 的 ORM/MR 打包图 | 未提供通用拆图或打包重映射；G/B/A 分量、反相等需要额外处理时跳过，不能直接塞入独立通道 |
| 玻璃、水、透明塑料、树叶裁切、双面植被、皮肤、清漆 | 需要对应的透明/裁切/特殊着色母材质；本版不把它们强制变成普通不透明材质 |
| 自发光、顶点偏移、复杂 UV、分层混合、Substrate、自定义 HLSL | 不承诺迁移效果；无法解析时保留原材质并显示原因 |

## 使用方式

界面仍保持“选母材质 → 选模型 → 一键替换”。无需逐个选择贴图。目标母材质需提供对应纹理参数，例如 T_BaseColor、T_Normal、T_Roughness、T_Metallic、T_Specular、T_AO。没有图的通道不会凭空补图。原始材质和原始贴图保留，新实例保存在 /Game/ConvertedMaterials。

仅有图槽还不够：有纯色或乘色的基础色需要可识别的颜色参数；其他数值、开关沿用现有映射规则及目标母材质控制。更换母材质不等于烘焙整个旧 Shader，Phong 与 PBR 的最终光照也可能不同。

本版不新增运行时依赖，不增加界面配置。图结构按原母材质缓存，实例参数分别读取。遇到同一节点多次连接不同输入时，当前 UE Python API 不能可靠报告每个输入的分量，工具采取保留策略。

## 验证

- 45 项普通 Python 回归测试通过。
- UE 5.8.3 独立工程原生测试：四种新增模板；直接采样、静态开关实例覆盖、Lerp、乘色、转接、函数、材质属性；11 个源材质完整转换，21 项贴图和乘色参数回读。
- 重新导入 13 个 FBX：405 个材质及 405 个材质槽全部替换，405 项贴图回读一致，替换约 11 秒（不含导入）。场景写回、参数保存、动态实例固化、A→B 槽位错序/增减、重复执行及独立进程重载检查通过。
- 原生检查使用 Commandlet + NullRHI，证明资产、引用和参数流程；未做 GPU 画面逐像素对比，不代表各素材效果完全一致。其他 UE 5.x 版本尚未逐版实测。

维护者在隔离工程执行 tests/ue_material_compat.py；端到端部分需在该工程准备测试母材质 /Game/DigitalTwin/MasterMaterials/M_DT_CustomPBR（六个 T_ 通道、BaseColor_Tint 和相应开关）。不要在正式工程直接运行测试脚本。
