"""Test management router composed from focused subrouters."""

from fastapi import APIRouter

from app.routers import (
    test_case_export_jobs,
    test_case_imports,
    generated_test_files,
    test_management_ai,
    test_management_audit,
    test_management_baselines,
    test_management_case_files,
    test_management_cases,
    test_management_data_exports,
    test_management_editing,
    test_management_environments,
    test_management_exports,
    test_management_fields,
    test_management_library,
    test_management_plan_runs,
    test_management_plans,
    test_management_folders,
    test_management_requirements,
    test_management_run_results,
    test_management_shared_steps,
    test_management_signatures,
    test_management_strategies,
    test_management_suite_reviews,
)

router = APIRouter(prefix="/api/v1/test-management", tags=["Test Management"])

# Before the cases router: its static POST /cases/bulk must be matched first.
router.include_router(test_management_editing.router)
router.include_router(generated_test_files.router)
router.include_router(test_management_cases.router)
router.include_router(test_management_library.router)
router.include_router(test_management_ai.router)
router.include_router(test_management_plans.router)
router.include_router(test_management_plan_runs.router)
router.include_router(test_management_run_results.router)
router.include_router(test_management_environments.router)
router.include_router(test_management_folders.router)
router.include_router(test_management_fields.router)
router.include_router(test_management_shared_steps.router)
router.include_router(test_management_case_files.router)
router.include_router(test_management_requirements.router)
router.include_router(test_management_strategies.router)
router.include_router(test_management_baselines.router)
router.include_router(test_management_signatures.router)
router.include_router(test_management_audit.router)
router.include_router(test_management_exports.router)
router.include_router(test_management_data_exports.router)
router.include_router(test_management_suite_reviews.router)
# TM-2 E4: /case-exports (its ticket download is a PUBLIC router, registered in bootstrap).
router.include_router(test_case_export_jobs.router)
router.include_router(test_case_imports.router)
