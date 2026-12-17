from django.urls import path

from . import views

# app_name lets templates write {% url "cases:case_detail" case.reference %}.
app_name = "cases"

urlpatterns = [
    # Public zone
    path("case/", views.track_case, name="track_case"),
    # Staff zone
    path("staff/", views.dashboard, name="dashboard"),
    path("staff/projects/", views.project_list, name="project_list"),
    path("staff/projects/add/", views.project_add, name="project_add"),
    path("staff/cases/", views.case_list, name="case_list"),
    path("staff/cases/open/", views.case_open, name="case_open"),
    # <str:reference> captures text from the URL (CMP-2026-00001) and passes it to the view.
    path("staff/cases/<str:reference>/", views.case_detail, name="case_detail"),
    path("staff/cases/<str:reference>/valuation/", views.case_valuation, name="case_valuation"),
    path("staff/cases/<str:reference>/stage/", views.case_stage, name="case_stage"),
    path("staff/cases/<str:reference>/extension/", views.case_extension, name="case_extension"),
    path("staff/cases/<str:reference>/arrangements/", views.case_arrangements,
         name="case_arrangements"),
    path("staff/cases/<str:reference>/claims/add/", views.claim_add, name="claim_add"),
    path("staff/claims/<int:pk>/status/", views.claim_status, name="claim_status"),
    path("staff/claims/<int:pk>/details/", views.claim_details, name="claim_details"),
    path("staff/claims/<int:pk>/payment/", views.payment_add, name="payment_add"),
    path("staff/claims/<int:pk>/receipt/", views.claim_receipt, name="claim_receipt"),
    path("staff/claims/<int:pk>/documents-receipt/", views.documents_receipt,
         name="documents_receipt"),
    path("staff/cases/<str:reference>/valuation-report/", views.valuation_report_update,
         name="valuation_report_update"),
    path("staff/cases/<str:reference>/valuation-items/add/", views.valuation_item_add,
         name="valuation_item_add"),
    path("staff/valuation-items/<int:pk>/delete/", views.valuation_item_delete,
         name="valuation_item_delete"),
    path("staff/documents/<int:pk>/", views.document_update, name="document_update"),
    path("staff/documents/<int:pk>/scan/", views.document_scan, name="document_scan"),
]
