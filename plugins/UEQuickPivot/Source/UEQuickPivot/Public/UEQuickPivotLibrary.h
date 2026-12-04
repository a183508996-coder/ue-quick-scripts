#pragma once

#include "CoreMinimal.h"
#include "Kismet/BlueprintFunctionLibrary.h"
#include "Engine/AssetUserData.h"
#include "UEQuickPivotLibrary.generated.h"

class AStaticMeshActor;
class UStaticMesh;

/** Serialized with the level; stripped from cooked games. Never overwrites the first snapshot. */
UCLASS()
class UEQUICKPIVOT_API UUEQuickPivotOriginal : public UAssetUserData
{
    GENERATED_BODY()
public:
    UPROPERTY() TObjectPtr<UStaticMesh> Mesh;
    UPROPERTY() FTransform WorldTransform;
    UPROPERTY() FTransform RelativeTransform;
    UPROPERTY() FTransform ParentTransform;
    UPROPERTY() TSoftObjectPtr<USceneComponent> ParentComponent;
    UPROPERTY() FVector PivotOffset;
    UPROPERTY() FGuid ActorGuid;
    virtual bool IsEditorOnly() const override { return true; }
};

/** Calls the actual Modeling Mode tool, not an editor pivot-offset approximation. */
UCLASS()
class UEQUICKPIVOT_API UUEQuickPivotLibrary : public UBlueprintFunctionLibrary
{
    GENERATED_BODY()
public:
    UFUNCTION(BlueprintCallable, Category="UE Quick Tools|Pivot")
    static FString BeginBatch();

    /** Exactly one StaticMeshActor must be selected. Returns an error or an empty string. */
    UFUNCTION(BlueprintCallable, Category="UE Quick Tools|Pivot")
    static FString ApplySelectedPivot(bool bTop);

    UFUNCTION(BlueprintCallable, Category="UE Quick Tools|Pivot")
    static void EndBatch();

    UFUNCTION(BlueprintCallable, Category="UE Quick Tools|Pivot")
    static FString CaptureOriginal(AStaticMeshActor* Actor);

    UFUNCTION(BlueprintCallable, Category="UE Quick Tools|Pivot")
    static FString RestoreOriginal(AStaticMeshActor* Actor);

    UFUNCTION(BlueprintPure, Category="UE Quick Tools|Pivot")
    static bool HasOriginal(AStaticMeshActor* Actor);

    UFUNCTION(BlueprintPure, Category="UE Quick Tools|Pivot")
    static FString ValidationError(AStaticMeshActor* Actor);

    UFUNCTION(BlueprintPure, Category="UE Quick Tools|Pivot")
    static FVector TargetPoint(AStaticMeshActor* Actor, bool bTop);

    UFUNCTION(BlueprintPure, Category="UE Quick Tools|Pivot")
    static TArray<FVector> GeometrySamples(AStaticMeshActor* Actor);

    /** Restore an in-flight operation without round-tripping mirrored relative rotations. */
    UFUNCTION(BlueprintCallable, Category="UE Quick Tools|Pivot")
    static FString RestoreReferenceState(AStaticMeshActor* Actor, UStaticMesh* Mesh, FTransform RelativeTransform, FVector PivotOffset);

    UFUNCTION(BlueprintPure, Category="UE Quick Tools|Pivot")
    static int32 BridgeVersion() { return 1; }
};
