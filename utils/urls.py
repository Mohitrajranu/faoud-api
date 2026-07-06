from django.urls import include, path
from .views import  AMBrandsWorkspaceBrandCreateView, AMBrandsWorkspaceBrandDetailView, AMBrandsWorkspaceBrandEditView, AMBrandsWorkspaceBrandOwnerListView, AMBrandsWorkspaceBrandOwnerUpdateView, AMBrandsWorkspaceBrandProductsView, AMBrandsWorkspaceCaseCreateView, AMBrandsWorkspaceListView, AddAddressView, AddressListView, BrandCompletion, BrandCreateView, BrandDetailView, BrandUpdateView, BrandViewSet, BriefCreateView, BriefDetailView, BriefListView, CaseDocumentsView, DispatchAPIView, DocumentUpdateAPIView, FetchAllDocumentsAPIView, FetchDocumentsByBidAPIView, FieldUpload, LatestDocumentView, ManagementBrandDetailView, ManagementBrandListView, MenuView, QCEntryAPIView, SelectDocumentView, UploadDocumentAPIView, UploadDocumentView, DispatchSetDeliveryTypeAPIView, DispatchPackingUpdateAPIView, DispatchDetailsUpdateAPIView, DispatchPickupAPIView, PickupSlotListCreateAPIView, PickupSlotUpdateAPIView, PickupSlotSelectAPIView
from rest_framework.routers import DefaultRouter

router = DefaultRouter()

router.register(r'brands', BrandViewSet, basename='brand')

urlpatterns = [
    path('register-brand/', BrandCreateView.as_view(), name='register-brand'),
    path('menu/', MenuView.as_view(), name='menu-api'),
    path('brief/create/', BriefCreateView.as_view(), name='brief-create'),
    path('brief/<int:brief_id>/', BriefDetailView.as_view(), name='brief-detail'),
    path('cases/<int:case_id>/briefs/', BriefListView.as_view(), name='brief-list'),
    path('cases/<int:case_id>/documents/<str:document_type>/upload/', UploadDocumentView.as_view(), name='upload-document'),
    path('cases/<int:case_id>/documents/<str:document_type>/latest/', LatestDocumentView.as_view(), name='latest-document'),
    path('documents/<int:document_id>/select/', SelectDocumentView.as_view(), name='select-document'),
    path('cases/<int:case_id>/documents/', CaseDocumentsView.as_view(), name='case-documents'),
    path('qcs/completed/', QCEntryAPIView.as_view()),  # For listing completed QCs
    path('qcs/<int:pk>/update-qc/', QCEntryAPIView.as_view()),  # For updating a specific QC entry
    path('qcs/', QCEntryAPIView.as_view()),  # For creating new QC entries
    path('dispatch/<int:case_id>/', DispatchAPIView.as_view(), name='dispatch-details'),  # Fetch or update dispatch details
    # New role-based dispatch flow endpoints
    path('dispatch/<int:case_id>/set-delivery-type/', DispatchSetDeliveryTypeAPIView.as_view(), name='dispatch-set-delivery-type'),
    path('dispatch/<int:case_id>/packing/', DispatchPackingUpdateAPIView.as_view(), name='dispatch-packing-update'),
    path('dispatch/<int:case_id>/details/', DispatchDetailsUpdateAPIView.as_view(), name='dispatch-details-update'),
    path('dispatch/<int:case_id>/pickup/', DispatchPickupAPIView.as_view(), name='dispatch-pickup'),
    # Pickup slot endpoints
    path('dispatch/<int:case_id>/pickup-slots/', PickupSlotListCreateAPIView.as_view(), name='pickup-slot-list-create'),
    path('dispatch/<int:case_id>/pickup-slots/<int:slot_id>/', PickupSlotUpdateAPIView.as_view(), name='pickup-slot-update'),
    path('dispatch/<int:case_id>/pickup-slots/select/', PickupSlotSelectAPIView.as_view(), name='pickup-slot-select'),
    path('addresses/add/', AddAddressView.as_view(), name='add-address'),
    path('brands/create/', BrandCreateView.as_view(), name='brand-create'),
    path('addresses/', AddressListView.as_view(), name='list-addresses'),
    path('brands/<int:case_id>/', BrandDetailView.as_view(), name='brand-detail'),
    path('brands/<int:brand_id>/update/', BrandUpdateView.as_view(), name='brand-update'),
    path('brands/<int:brand_id>/completion/', BrandCompletion.as_view()),
    path('brands/<int:brand_id>/upload/<str:field>/', FieldUpload.as_view()),
    path('management/brands/', ManagementBrandListView.as_view(), name='management-brand-list'),
    path('management/brands/<int:brand_id>/', ManagementBrandDetailView.as_view(), name='management-brand-detail'),
    path('management/am-brands-workspace/', AMBrandsWorkspaceListView.as_view(), name='am-brands-workspace-list'),
    path('management/am-brands-workspace/brand-owners/', AMBrandsWorkspaceBrandOwnerListView.as_view(), name='am-brands-workspace-brand-owner-list'),
    path('management/am-brands-workspace/brands/<int:brand_id>/', AMBrandsWorkspaceBrandDetailView.as_view(), name='am-brands-workspace-brand-detail'),
    path('management/am-brands-workspace/brands/<int:brand_id>/products/', AMBrandsWorkspaceBrandProductsView.as_view(), name='am-brands-workspace-brand-products'),
    path('management/am-brands-workspace/brands/<int:brand_id>/cases/create/', AMBrandsWorkspaceCaseCreateView.as_view(), name='am-brands-workspace-case-create'),
    path('management/am-brands-workspace/brands/<int:brand_id>/edit/', AMBrandsWorkspaceBrandEditView.as_view(), name='am-brands-workspace-brand-edit'),
    path('management/am-brands-workspace/brands/create/', AMBrandsWorkspaceBrandCreateView.as_view(), name='am-brands-workspace-brand-create'),
    path('management/am-brands-workspace/brand-owners/<int:owner_id>/', AMBrandsWorkspaceBrandOwnerUpdateView.as_view(), name='am-brands-workspace-brand-owner-update'),
    path('', include(router.urls)),

     path('documents/upload/<int:case_id>/<str:document_type>/', UploadDocumentAPIView.as_view(), name='upload_document'),

    # Endpoint to update or create a document by case_id
    path('documents/update/<int:case_id>/<str:document_type>/', DocumentUpdateAPIView.as_view(), name='update_document'),

    # Endpoint to fetch all documents for a case
    path('documents/<int:case_id>/', FetchAllDocumentsAPIView.as_view(), name='fetch_documents'),
    path('documents/bid/<int:bid_id>/', FetchDocumentsByBidAPIView.as_view(), name='fetch-documents-by-bid'),
]
