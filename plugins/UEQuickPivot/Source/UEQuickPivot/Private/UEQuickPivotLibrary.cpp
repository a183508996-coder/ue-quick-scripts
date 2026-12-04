#include "UEQuickPivotLibrary.h"
#include "Editor.h"
#include "EditorModeManager.h"
#include "Engine/StaticMeshActor.h"
#include "Engine/Selection.h"
#include "Components/StaticMeshComponent.h"
#include "ModelingToolsEditorMode.h"
#include "EditPivotTool.h"
#include "InteractiveToolManager.h"
#include "Modules/ModuleManager.h"
#include "ScopedTransaction.h"
#include "Engine/StaticMesh.h"
#include "MeshDescription.h"
#include "InteractiveGizmoManager.h"
#include "BaseGizmos/TransformGizmoUtil.h"
#include "BaseGizmos/CombinedTransformGizmo.h"
#include "BaseGizmos/TransformProxy.h"

IMPLEMENT_MODULE(FDefaultModuleImpl, UEQuickPivot)

namespace
{
    bool bBatchActive = false;
    bool bOpenedMode = false;
    UEdMode* Mode()
    {
        return GLevelEditorModeTools().GetActiveScriptableMode(
            UModelingToolsEditorMode::EM_ModelingToolsEditorModeId);
    }
    UUEQuickPivotOriginal* Original(AStaticMeshActor* Actor)
    {
        if (!IsValid(Actor)) return nullptr;
        auto* Data = Cast<UUEQuickPivotOriginal>(Actor->GetStaticMeshComponent()->GetAssetUserDataOfClass(UUEQuickPivotOriginal::StaticClass()));
        return Data && Data->ActorGuid == Actor->GetActorGuid() ? Data : nullptr;
    }
    void SetWorldLocationOnly(USceneComponent* Component, const FVector& WorldLocation)
    {
        USceneComponent* Parent = Component->GetAttachParent();
        const FVector Local = Parent ? Parent->GetSocketTransform(Component->GetAttachSocketName()).InverseTransformPosition(WorldLocation) : WorldLocation;
        // Standard movement setters round-trip through a world rotation, which drifts
        // under mirrored non-uniform parents. This is an editor-only correction;
        // explicitly propagate to rendering, physics, bounds and overlap state.
        Component->SetRelativeLocation_Direct(Local);
        Component->UpdateComponentToWorld(EUpdateTransformFlags::None, ETeleportType::TeleportPhysics);
        Component->UpdateOverlaps();
    }
    void SetEditorRelativeTransform(USceneComponent* Component, const FTransform& Transform)
    {
        Component->SetRelativeTransform_Direct(Transform);
        Component->UpdateComponentToWorld(EUpdateTransformFlags::None, ETeleportType::TeleportPhysics);
        Component->UpdateOverlaps();
    }
}

FString UUEQuickPivotLibrary::ValidationError(AStaticMeshActor* Actor)
{
    if (!IsValid(Actor) || !Actor->GetStaticMeshComponent()->GetStaticMesh()) return TEXT("No static mesh.");
    TInlineComponentArray<USceneComponent*> SceneComponents(Actor);
    if (SceneComponents.Num() != 1 || Actor->GetRootComponent() != Actor->GetStaticMeshComponent())
        return TEXT("Only a single root StaticMeshComponent is supported; multi-component actor skipped.");
    if (Actor->GetRootComponent()->IsUsingAbsoluteLocation() || Actor->GetRootComponent()->IsUsingAbsoluteRotation() || Actor->GetRootComponent()->IsUsingAbsoluteScale())
        return TEXT("Absolute component transform flags require a separate migration; skipped.");
    if (!Actor->GetRootComponent()->GetAttachSocketName().IsNone())
        return TEXT("Socket attachments require a separate migration; skipped.");
    UStaticMesh* Mesh = Actor->GetStaticMeshComponent()->GetStaticMesh();
    if (Mesh->Sockets.Num()) return TEXT("Mesh sockets require a separate migration; skipped.");
    if (Mesh->ComplexCollisionMesh) return TEXT("Custom complex collision mesh requires a separate migration; skipped.");
    const FMeshDescription* Description = Mesh->GetMeshDescription(0);
    if (!Description || !Description->Vertices().Num()) return TEXT("No editable LOD0 mesh description.");
    return FString();
}

FVector UUEQuickPivotLibrary::TargetPoint(AStaticMeshActor* Actor, bool bTop)
{
    if (!ValidationError(Actor).IsEmpty()) return FVector::ZeroVector;
    auto* Component = Actor->GetStaticMeshComponent();
    const FMeshDescription* Description = Component->GetStaticMesh()->GetMeshDescription(0);
    FBox Box(ForceInit);
    const auto Positions = Description->GetVertexPositions();
    for (const FVertexID Id : Description->Vertices().GetElementIDs())
        Box += Component->GetComponentTransform().TransformPosition(FVector(Positions[Id]));
    FVector Point = Box.GetCenter();
    Point.Z = bTop ? Box.Max.Z : Box.Min.Z;
    return Point;
}

TArray<FVector> UUEQuickPivotLibrary::GeometrySamples(AStaticMeshActor* Actor)
{
    TArray<FVector> Result;
    if (!ValidationError(Actor).IsEmpty()) return Result;
    auto* Component = Actor->GetStaticMeshComponent();
    const FMeshDescription* Description = Component->GetStaticMesh()->GetMeshDescription(0);
    const auto Positions = Description->GetVertexPositions();
    const int32 Stride = FMath::Max(1, Description->Vertices().Num() / 32);
    int32 Index = 0;
    for (const FVertexID Id : Description->Vertices().GetElementIDs())
    {
        if ((Index++ % Stride) == 0)
            Result.Add(Component->GetComponentTransform().TransformPosition(FVector(Positions[Id])));
    }
    return Result;
}

bool UUEQuickPivotLibrary::HasOriginal(AStaticMeshActor* Actor)
{
    auto* Data = Original(Actor);
    return Data && IsValid(Data->Mesh);
}

FString UUEQuickPivotLibrary::RestoreReferenceState(AStaticMeshActor* Actor, UStaticMesh* Mesh, FTransform RelativeTransform, FVector PivotOffset)
{
    if (!IsValid(Actor) || !IsValid(Mesh)) return TEXT("Missing actor or mesh for recovery.");
    TArray<AActor*> Children;
    Actor->GetAttachedActors(Children, true, true);
    TArray<FVector> Locations;
    for (AActor* Child : Children) Locations.Add(Child->GetActorLocation());
    Actor->Modify();
    auto* Component = Actor->GetStaticMeshComponent();
    Component->Modify();
    Component->SetStaticMesh(Mesh);
    SetEditorRelativeTransform(Component, RelativeTransform);
    Actor->SetPivotOffset(PivotOffset);
    for (int32 Index = 0; Index < Children.Num(); ++Index)
    {
        Children[Index]->Modify();
        SetWorldLocationOnly(Children[Index]->GetRootComponent(), Locations[Index]);
    }
    Actor->MarkPackageDirty();
    return FString();
}

FString UUEQuickPivotLibrary::CaptureOriginal(AStaticMeshActor* Actor)
{
    if (!IsValid(Actor) || !Actor->GetStaticMeshComponent()->GetStaticMesh())
        return TEXT("No source mesh.");
    if (HasOriginal(Actor)) return FString();
    FScopedTransaction Transaction(NSLOCTEXT("UEQuickPivot", "Capture", "Remember initial pivot state"));
    auto* Component = Actor->GetStaticMeshComponent();
    Component->Modify();
    auto* Data = NewObject<UUEQuickPivotOriginal>(Component, NAME_None, RF_Transactional);
    Data->Mesh = Component->GetStaticMesh();
    Data->WorldTransform = Component->GetComponentTransform();
    Data->RelativeTransform = Component->GetRelativeTransform();
    Data->ParentComponent = Component->GetAttachParent();
    Data->ParentTransform = Component->GetAttachParent() ? Component->GetAttachParent()->GetComponentTransform() : FTransform::Identity;
    Data->PivotOffset = Actor->GetPivotOffset();
    Data->ActorGuid = Actor->GetActorGuid();
    Component->AddAssetUserData(Data);
    Actor->MarkPackageDirty();
    return FString();
}

FString UUEQuickPivotLibrary::RestoreOriginal(AStaticMeshActor* Actor)
{
    auto* Data = Original(Actor);
    if (!Data || !IsValid(Data->Mesh)) return TEXT("No initial snapshot for this actor.");
    auto* Component = Actor->GetStaticMeshComponent();
    auto* Parent = Component->GetAttachParent();
    if (Parent != Data->ParentComponent.Get() || (Parent &&
        (!Parent->GetComponentQuat().Equals(Data->ParentTransform.GetRotation(), 0.0001) ||
         !Parent->GetComponentScale().Equals(Data->ParentTransform.GetScale3D(), 0.0001))))
        return TEXT("Parent attachment, rotation or scale changed since capture. Restore the original parent basis first, then retry.");
    TArray<AActor*> Descendants;
    Actor->GetAttachedActors(Descendants, true, true);
    TArray<FTransform> Transforms;
    for (AActor* Child : Descendants) Transforms.Add(Child->GetActorTransform());
    FScopedTransaction Transaction(NSLOCTEXT("UEQuickPivot", "Restore", "Restore initial mesh pivot"));
    Actor->Modify();
    Component->Modify();
    Component->SetStaticMesh(Data->Mesh);
    Component->SetWorldTransform(Data->WorldTransform, false, nullptr, ETeleportType::TeleportPhysics);
    if (Parent == Data->ParentComponent.Get() && (!Parent ||
        (Parent->GetComponentQuat().Equals(Data->ParentTransform.GetRotation(), 0.0001) &&
         Parent->GetComponentScale().Equals(Data->ParentTransform.GetScale3D(), 0.0001))))
    {
        FTransform Relative = Component->GetRelativeTransform();
        Relative.SetRotation(Data->RelativeTransform.GetRotation());
        Relative.SetScale3D(Data->RelativeTransform.GetScale3D());
        Relative.SetTranslation(Parent ? Parent->GetSocketTransform(Component->GetAttachSocketName()).InverseTransformPosition(Data->WorldTransform.GetLocation()) : Data->WorldTransform.GetLocation());
        SetEditorRelativeTransform(Component, Relative);
    }
    Actor->SetPivotOffset(Data->PivotOffset);
    for (int32 Index = 0; Index < Descendants.Num(); ++Index)
    {
        Descendants[Index]->Modify();
        SetWorldLocationOnly(Descendants[Index]->GetRootComponent(), Transforms[Index].GetLocation());
    }
    Actor->MarkPackageDirty();
    return FString();
}

FString UUEQuickPivotLibrary::BeginBatch()
{
    if (!IsInGameThread() || !GEditor || GEditor->PlayWorld || IsRunningCommandlet())
        return TEXT("Requires the level editor, outside Play mode.");
    if (bBatchActive) return TEXT("A native pivot batch is already active.");
    auto& Modes = GLevelEditorModeTools();
    bOpenedMode = !Modes.IsModeActive(UModelingToolsEditorMode::EM_ModelingToolsEditorModeId);
    if (bOpenedMode) Modes.ActivateMode(UModelingToolsEditorMode::EM_ModelingToolsEditorModeId);
    UEdMode* ActiveMode = Mode();
    if (!ActiveMode || !ActiveMode->GetToolManager())
    {
        if (bOpenedMode) Modes.DeactivateMode(UModelingToolsEditorMode::EM_ModelingToolsEditorModeId);
        bOpenedMode = false;
        return TEXT("Modeling Mode could not be activated.");
    }
    if (ActiveMode->GetToolManager()->HasAnyActiveTool())
        return TEXT("Finish or cancel the current Modeling tool first.");
    bBatchActive = true;
    return FString();
}

FString UUEQuickPivotLibrary::ApplySelectedPivot(bool bTop)
{
    UEdMode* ActiveMode = Mode();
    if (!bBatchActive || !ActiveMode) return TEXT("BeginBatch must succeed first.");
    auto* Manager = ActiveMode->GetToolManager();
    if (!Manager || Manager->HasAnyActiveTool()) return TEXT("Another modeling tool is active.");
    AStaticMeshActor* Actor = Cast<AStaticMeshActor>(GEditor->GetSelectedActors()->GetTop<AActor>());
    if (!Actor || GEditor->GetSelectedActorCount() != 1 || !Actor->GetStaticMeshComponent()->GetStaticMesh())
        return TEXT("Select exactly one StaticMeshActor with a mesh.");
    const FString InvalidReason = ValidationError(Actor);
    if (!InvalidReason.IsEmpty()) return InvalidReason;
    const FString ToolId(TEXT("BeginEditPivotTool"));
    const FQuat OriginalRotation = Actor->GetStaticMeshComponent()->GetComponentQuat();
    const FTransform OriginalRelative = Actor->GetStaticMeshComponent()->GetRelativeTransform();
    const FVector ExpectedLocation = TargetPoint(Actor, bTop);
    if (!Manager->CanActivateTool(EToolSide::Left, ToolId) ||
        !Manager->SelectActiveToolType(EToolSide::Left, ToolId) ||
        !Manager->ActivateTool(EToolSide::Left))
        return TEXT("The native Edit Pivot tool rejected this mesh.");
    UEditPivotTool* Tool = Cast<UEditPivotTool>(Manager->GetActiveTool(EToolSide::Left));
    if (!Tool)
    {
        Manager->DeactivateTool(EToolSide::Left, EToolShutdownType::Cancel);
        return TEXT("Unexpected native tool type.");
    }
    // Native Edit Pivot does not compensate attached child actors. Keep their world poses.
    TArray<AActor*> Descendants;
    Actor->GetAttachedActors(Descendants, true, true);
    TArray<FTransform> ChildTransforms;
    for (AActor* Child : Descendants) ChildTransforms.Add(Child->GetActorTransform());
    Tool->TransformProps->bApplyToAllLODs = true;
    Tool->EditPivotActions->bUseWorldBox = true;
    Tool->RequestAction(bTop ? EEditPivotToolActions::Top : EEditPivotToolActions::Bottom);
    Tool->OnTick(0.0f);
    // World-box actions reset orientation. Retain the component's orientation using the
    // native gizmo, so negative/non-uniformly scaled parents do not change their basis.
    bool bAdjustedGizmo = false;
    for (UInteractiveGizmo* Gizmo : Manager->GetPairedGizmoManager()->FindAllGizmosOfType(
        UCombinedTransformGizmoContextObject::CustomThreeAxisTransformBuilderIdentifier))
    {
        auto* TransformGizmo = Cast<UCombinedTransformGizmo>(Gizmo);
        if (TransformGizmo && TransformGizmo->ActiveTarget && TransformGizmo->ActiveTarget->GetOuter() == Tool)
        {
            FTransform PivotTransform = TransformGizmo->GetGizmoTransform();
            PivotTransform.SetRotation(OriginalRotation);
            TransformGizmo->SetNewGizmoTransform(PivotTransform);
            bAdjustedGizmo = true;
        }
    }
    if (!bAdjustedGizmo)
    {
        Manager->DeactivateTool(EToolSide::Left, EToolShutdownType::Cancel);
        return TEXT("Could not locate the native pivot gizmo; mesh was not baked.");
    }
    Manager->DeactivateTool(EToolSide::Left, EToolShutdownType::Accept);
    FTransform NewRelative = Actor->GetStaticMeshComponent()->GetRelativeTransform();
    NewRelative.SetRotation(OriginalRelative.GetRotation());
    NewRelative.SetScale3D(OriginalRelative.GetScale3D());
    USceneComponent* Parent = Actor->GetStaticMeshComponent()->GetAttachParent();
    NewRelative.SetTranslation(Parent ? Parent->GetSocketTransform(Actor->GetStaticMeshComponent()->GetAttachSocketName()).InverseTransformPosition(ExpectedLocation) : ExpectedLocation);
    SetEditorRelativeTransform(Actor->GetStaticMeshComponent(), NewRelative);
    for (int32 Index = 0; Index < Descendants.Num(); ++Index)
    {
        Descendants[Index]->Modify();
        // Pivot baking only translates the parent. Preserve child rotation/scale exactly;
        // recomputing an entire relative TRS can introduce errors with negative scales.
        SetWorldLocationOnly(Descendants[Index]->GetRootComponent(), ChildTransforms[Index].GetLocation());
    }
    Actor->Modify();
    Actor->SetPivotOffset(FVector::ZeroVector);
    return FString();
}

void UUEQuickPivotLibrary::EndBatch()
{
    if (!bBatchActive) return;
    if (UEdMode* ActiveMode = Mode())
    {
        if (auto* Manager = ActiveMode->GetToolManager(); Manager && Manager->HasAnyActiveTool())
            Manager->DeactivateTool(EToolSide::Left, EToolShutdownType::Cancel);
    }
    if (bOpenedMode)
        GLevelEditorModeTools().DeactivateMode(UModelingToolsEditorMode::EM_ModelingToolsEditorModeId);
    bBatchActive = false;
    bOpenedMode = false;
}
