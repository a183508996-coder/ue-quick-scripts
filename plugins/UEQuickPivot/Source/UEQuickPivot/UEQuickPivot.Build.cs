using UnrealBuildTool;

public class UEQuickPivot : ModuleRules
{
    public UEQuickPivot(ReadOnlyTargetRules Target) : base(Target)
    {
        PCHUsage = PCHUsageMode.UseExplicitOrSharedPCHs;
        PublicDependencyModuleNames.AddRange(new[] { "Core", "CoreUObject", "Engine" });
        PrivateDependencyModuleNames.AddRange(new[] {
            "UnrealEd", "EditorFramework", "InteractiveToolsFramework",
            "ModelingToolsEditorMode", "MeshModelingToolsExp", "ModelingComponents",
            "GeometryCore", "GeometryFramework", "InputCore", "MeshDescription"
        });
    }
}
