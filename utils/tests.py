from datetime import timedelta

from django.contrib.auth.models import Group, User
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient, APITestCase

from case.models import Case, OperationalStatus, ProgressStage, Stage
from product.models import Category, Product, Subcategory
from services.models import ServiceOffering, ServiceRequest
from user.models import AM, BrandOwner, FactoryOwner, LoginEvent
from utils.models import Brand


@override_settings(ROOT_URLCONF="shadow.urls")
class ManagementBrandAnalyticsAPITest(APITestCase):
    def setUp(self):
        self.client = APIClient()
        self.super_group = Group.objects.create(name="superAM")
        self.no_brand_info_group = Group.objects.create(name="noBrandInfo")
        self.management_group = Group.objects.create(name="MNGMNT")

        self.stage_brief = Stage.objects.create(name="Brief", order=1)
        self.stage_orders = Stage.objects.create(name="Orders", order=2)
        self.ops_status = OperationalStatus.objects.create(name="QA")

        self.super_user = User.objects.create_user(username="super", password="pass")
        self.super_am = AM.objects.create(user=self.super_user, name="Super User")
        self.super_user.groups.add(self.super_group)

        self.management_user = User.objects.create_user(username="management", password="pass")
        self.management_am = AM.objects.create(user=self.management_user, name="Management User")
        self.management_user.groups.add(self.management_group)

        self.plain_am_user = User.objects.create_user(username="plain-am", password="pass")
        self.plain_am = AM.objects.create(user=self.plain_am_user, name="Plain AM")

        self.brand_owner_user = User.objects.create_user(username="brand-owner", password="pass")
        self.brand_owner = BrandOwner.objects.create(user=self.brand_owner_user, name="Brand Owner")
        self.second_brand_owner_user = User.objects.create_user(username="brand-owner-2", password="pass")
        self.second_brand_owner = BrandOwner.objects.create(user=self.second_brand_owner_user, name="Brand Owner 2")

        self.factory_owner_user = User.objects.create_user(username="factory-owner", password="pass")
        self.factory_owner = FactoryOwner.objects.create(user=self.factory_owner_user, name="Factory Owner")

        self.brand = Brand.objects.create(
            name="Acme Beauty",
            country="India",
            website="acme.example.com",
            legal_entity="Acme Beauty Pvt Ltd",
            director_name="Sensitive Director",
            director_number="9999999999",
            director_email="director@example.com",
            poc_name="Sensitive POC",
            poc_number="8888888888",
            poc_email="poc@example.com",
            office_address="Top secret office",
            gst_number="GST12345",
        )
        self.brand_owner.brands.add(self.brand)

        self.other_brand = Brand.objects.create(
            name="Zen Labs",
            country="India",
            website="zen.example.com",
            legal_entity="Zen Labs LLP",
        )
        self.second_brand_owner.brands.add(self.other_brand)

        now = timezone.now()
        self.active_case = Case.objects.create(
            brand_owner=self.brand_owner,
            name="Active Assigned Case",
            category="npd_without",
            active=0,
        )
        self.active_case.am.add(self.super_am)
        ProgressStage.objects.create(
            case=self.active_case,
            stage=self.stage_orders,
            order_in_timeline=2,
            completion_date=now.date(),
        )
        self.active_case.case_operational_statuses.create(status=self.ops_status, state="in_process")

        self.stale_unassigned_case = Case.objects.create(
            brand_owner=self.brand_owner,
            name="Stale Unassigned Case",
            category="onboarding",
            active=0,
        )
        Case.objects.filter(pk=self.stale_unassigned_case.pk).update(updated_at=now - timedelta(days=20))
        self.stale_unassigned_case.refresh_from_db()

        self.archived_case = Case.objects.create(
            brand_owner=self.brand_owner,
            name="Archived Case",
            category="npd_without",
            active=1,
        )

        self.deleted_case = Case.objects.create(
            brand_owner=self.brand_owner,
            name="Deleted Case",
            category="npd_without",
            active=2,
        )

        self.other_active_case = Case.objects.create(
            brand_owner=self.second_brand_owner,
            name="Zen Active Case",
            category="dormantProduct",
            active=0,
        )
        self.other_active_case.am.add(self.management_am)

        self.list_url = reverse("management-brand-list")
        self.detail_url = reverse("management-brand-detail", kwargs={"brand_id": self.brand.id})

    def authenticate(self, user):
        self.client.force_authenticate(user=user)

    def test_super_am_can_access_list_and_detail(self):
        self.authenticate(self.super_user)

        list_response = self.client.get(self.list_url)
        detail_response = self.client.get(self.detail_url)

        self.assertEqual(list_response.status_code, status.HTTP_200_OK)
        self.assertEqual(detail_response.status_code, status.HTTP_200_OK)

    def test_management_am_can_access_list_and_detail(self):
        self.authenticate(self.management_user)

        self.assertEqual(self.client.get(self.list_url).status_code, status.HTTP_200_OK)
        self.assertEqual(self.client.get(self.detail_url).status_code, status.HTTP_200_OK)

    def test_plain_am_brand_owner_factory_owner_and_anonymous_are_denied(self):
        self.authenticate(self.plain_am_user)
        self.assertEqual(self.client.get(self.list_url).status_code, status.HTTP_403_FORBIDDEN)

        self.authenticate(self.brand_owner_user)
        self.assertEqual(self.client.get(self.list_url).status_code, status.HTTP_403_FORBIDDEN)

        self.authenticate(self.factory_owner_user)
        self.assertEqual(self.client.get(self.list_url).status_code, status.HTTP_403_FORBIDDEN)

        self.client.force_authenticate(user=None)
        self.assertIn(self.client.get(self.list_url).status_code, {status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN})

    def test_list_payload_is_narrow_and_counts_exclude_deleted(self):
        self.authenticate(self.super_user)

        response = self.client.get(self.list_url, {"search": "Acme"})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)

        item = response.data[0]
        self.assertEqual(item["active_case_count"], 2)
        self.assertEqual(item["archived_case_count"], 1)
        self.assertEqual(item["total_non_deleted_case_count"], 3)
        self.assertEqual(item["stale_active_case_count"], 1)
        self.assertEqual(item["unassigned_active_case_count"], 1)
        self.assertIn("stale_cases", item["health_flags"])
        self.assertIn("unassigned_cases", item["health_flags"])
        self.assertIn("missing_gst", item["health_flags"])
        self.assertIn("missing_tm", item["health_flags"])
        self.assertIn("missing_registration", item["health_flags"])

        for forbidden_key in [
            "director_name",
            "director_number",
            "director_email",
            "poc_name",
            "poc_number",
            "poc_email",
            "office_address",
            "gst_certificate",
            "tm_certificate",
            "registration_certificate",
        ]:
            self.assertNotIn(forbidden_key, item)

    def test_detail_payload_contains_only_active_cases_and_omits_sensitive_fields(self):
        self.authenticate(self.super_user)
        response = self.client.get(self.detail_url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["archived_cases_count"], 1)
        self.assertEqual(len(response.data["active_cases"]), 2)
        self.assertEqual(response.data["analysis_summary"]["total_non_deleted_case_count"], 3)

        active_case_ids = {row["id"] for row in response.data["active_cases"]}
        self.assertNotIn(self.archived_case.id, active_case_ids)
        self.assertNotIn(self.deleted_case.id, active_case_ids)

        stale_row = next(row for row in response.data["active_cases"] if row["id"] == self.stale_unassigned_case.id)
        assigned_row = next(row for row in response.data["active_cases"] if row["id"] == self.active_case.id)
        self.assertEqual(stale_row["is_stale"], True)
        self.assertEqual(assigned_row["current_stage"], "Orders")
        self.assertEqual(assigned_row["operations_stage"], "1 in process • 0 done")

        for forbidden_key in [
            "director_name",
            "director_number",
            "director_email",
            "poc_name",
            "poc_number",
            "poc_email",
            "office_address",
        ]:
            self.assertNotIn(forbidden_key, response.data["brand"])

    def test_compliance_filters_and_search_work(self):
        self.authenticate(self.super_user)

        response = self.client.get(self.list_url, {"compliance": "missing_tm"})
        returned_ids = {item["id"] for item in response.data}
        self.assertIn(self.brand.id, returned_ids)
        self.assertIn(self.other_brand.id, returned_ids)

        response = self.client.get(self.list_url, {"compliance": "complete"})
        self.assertEqual(response.data, [])

        response = self.client.get(self.list_url, {"search": "Zen"})
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]["name"], "Zen Labs")

    def test_ordering_and_stale_filter_work(self):
        self.authenticate(self.super_user)

        response = self.client.get(self.list_url, {"ordering": "-active_case_count"})
        self.assertEqual(response.data[0]["id"], self.brand.id)

        response = self.client.get(self.list_url, {"stale_only": "true"})
        self.assertEqual([item["id"] for item in response.data], [self.brand.id])


@override_settings(ROOT_URLCONF="shadow.urls")
class AMBrandsWorkspaceAPITest(APITestCase):
    def setUp(self):
        self.client = APIClient()
        self.super_group = Group.objects.create(name="superAM")
        self.no_brand_info_group = Group.objects.create(name="noBrandInfo")

        self.stage_review = Stage.objects.create(name="Review", order=1)
        self.ops_status = OperationalStatus.objects.create(name="Follow Up")
        self.offering = ServiceOffering.objects.create(
            code="NPD_BASIC",
            name="NPD Basic",
            service_type="NPD",
            base_price="1000.00",
        )

        self.am_user = User.objects.create_user(username="workspace-am", password="pass")
        self.am = AM.objects.create(user=self.am_user, name="Workspace AM")

        self.other_am_user = User.objects.create_user(username="other-am", password="pass")
        self.other_am = AM.objects.create(user=self.other_am_user, name="Other AM")

        self.no_brand_info_user = User.objects.create_user(username="no-brand-info-am", password="pass")
        self.no_brand_info_am = AM.objects.create(user=self.no_brand_info_user, name="No Brand Info AM")
        self.no_brand_info_user.groups.add(self.no_brand_info_group)

        self.privileged_am_user = User.objects.create_user(username="privileged-am", password="pass")
        self.privileged_am = AM.objects.create(user=self.privileged_am_user, name="Privileged AM")
        self.privileged_am_user.groups.add(self.super_group)

        self.brand_owner_user = User.objects.create_user(username="workspace-brand-owner", password="pass")
        self.brand_owner = BrandOwner.objects.create(
            user=self.brand_owner_user,
            name="Workspace Brand Owner",
            self_onboarded=True,
        )
        self.brand = Brand.objects.create(
            name="Northstar",
            legal_entity="Northstar Labs",
            country="India",
            notes="Initial note",
        )
        self.brand_owner.brands.add(self.brand)

        self.priority_case = Case.objects.create(
            brand_owner=self.brand_owner,
            name="Priority Launch",
            category="onboarding",
            active=0,
            color="red",
            priority="priority",
        )
        self.priority_case.am.add(self.am)
        self.priority_case.am.add(self.privileged_am)
        self.priority_case.am.add(self.no_brand_info_am)
        ProgressStage.objects.create(
            case=self.priority_case,
            stage=self.stage_review,
            order_in_timeline=1,
            completion_date=timezone.now().date(),
        )
        self.priority_case.case_operational_statuses.create(status=self.ops_status, state="in_process")

        self.normal_case = Case.objects.create(
            brand_owner=self.brand_owner,
            name="Regular Refill",
            category="npd_without",
            active=0,
            priority="normal",
        )
        self.normal_case.am.add(self.am)

        self.other_owner_user = User.objects.create_user(username="other-brand-owner", password="pass")
        self.other_owner = BrandOwner.objects.create(user=self.other_owner_user, name="Other Brand Owner")
        self.other_brand = Brand.objects.create(name="Elsewhere")
        self.other_owner.brands.add(self.other_brand)
        self.other_case = Case.objects.create(
            brand_owner=self.other_owner,
            name="Other AM Case",
            category="npd_without",
            active=0,
            priority="priority",
        )
        self.other_case.am.add(self.other_am)
        self.other_case.last_opened_by_am_at = timezone.now()
        self.other_case.save(update_fields=["last_opened_by_am_at"])

        self.service_request = ServiceRequest.objects.create(
            user=self.brand_owner_user,
            offering=self.offering,
            title="Packaging refresh",
            status="IN_REVIEW",
            currency="INR",
            list_price="1000.00",
            final_price="1000.00",
            internal_owner=self.am,
        )

        self.category = Category.objects.create(name="Skin Care", slug="skin-care")
        self.subcategory = Subcategory.objects.create(
            name="Face Wash",
            slug="face-wash",
            category=self.category,
        )
        self.brand_product = Product.objects.create(
            name="Northstar Cleanser",
            brand=self.brand,
            category=self.category,
            subcategory=self.subcategory,
            sku_and_pm="SKU-001",
        )
        self.other_brand_product = Product.objects.create(
            name="Elsewhere Product",
            brand=self.other_brand,
            category=self.category,
            subcategory=self.subcategory,
            sku_and_pm="SKU-002",
        )
        self.faoud_product = Product.objects.create(
            name="Faoud Serum",
            category=self.category,
            subcategory=self.subcategory,
            sku_and_pm="F-SKU-1",
            isFaoud_Product=True,
            is_original=True,
        )

        self.list_url = reverse("am-brands-workspace-list")
        self.detail_url = reverse("am-brands-workspace-brand-detail", kwargs={"brand_id": self.brand.id})
        self.brand_products_url = reverse("am-brands-workspace-brand-products", kwargs={"brand_id": self.brand.id})
        self.case_create_url = reverse("am-brands-workspace-case-create", kwargs={"brand_id": self.brand.id})
        self.owner_list_url = reverse("am-brands-workspace-brand-owner-list")
        self.brand_create_url = reverse("am-brands-workspace-brand-create")
        self.owner_update_url = reverse(
            "am-brands-workspace-brand-owner-update", kwargs={"owner_id": self.brand_owner.id}
        )
        self.case_priority_url = reverse("update-case-priority", kwargs={"case_id": self.normal_case.id})

    def authenticate(self, user):
        self.client.force_authenticate(user=user)

    def test_workspace_shows_all_brands_to_am_while_priority_cases_stay_scoped(self):
        self.authenticate(self.am_user)

        response = self.client.get(self.list_url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data["brands"]), 2)
        brands = {item["id"]: item for item in response.data["brands"]}
        self.assertEqual(brands[self.brand.id]["name"], "Northstar")
        self.assertEqual(
            brands[self.brand.id]["compliance"],
            {"gst": False, "tm": False, "registration": False},
        )
        self.assertEqual(brands[self.brand.id]["service_request_count"], 1)
        self.assertEqual(brands[self.brand.id]["total_case_count"], 2)
        self.assertEqual(brands[self.other_brand.id]["total_case_count"], 1)
        self.assertEqual(response.data["priority_cases"][0]["id"], self.priority_case.id)
        returned_case_ids = {item["id"] for item in response.data["priority_cases"]}
        self.assertNotIn(self.other_case.id, returned_case_ids)

    def test_priority_cases_exclude_inactive_and_dispatched_statuses(self):
        inactive_case = Case.objects.create(
            brand_owner=self.brand_owner,
            name="Inactive Priority Candidate",
            category="npd_without",
            active=0,
            priority="inactive",
        )
        inactive_case.am.add(self.am)

        dispatched_case = Case.objects.create(
            brand_owner=self.brand_owner,
            name="Dispatched Priority Candidate",
            category="npd_without",
            active=0,
            priority="dispatched",
        )
        dispatched_case.am.add(self.am)

        self.authenticate(self.am_user)
        response = self.client.get(self.list_url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        returned_case_ids = {item["id"] for item in response.data["priority_cases"]}
        self.assertNotIn(inactive_case.id, returned_case_ids)
        self.assertNotIn(dispatched_case.id, returned_case_ids)

    def test_workspace_detail_supports_case_search_and_service_requests(self):
        self.authenticate(self.am_user)

        response = self.client.get(self.detail_url, {"case_search": "Regular"})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["brand"]["name"], "Northstar")
        self.assertEqual(response.data["owner"]["id"], self.brand_owner.id)
        self.assertEqual(response.data["total_case_count"], 2)
        self.assertEqual(response.data["visible_case_count"], 1)
        self.assertEqual(len(response.data["cases"]), 1)
        self.assertEqual(response.data["cases"][0]["id"], self.normal_case.id)
        self.assertEqual(len(response.data["service_requests"]), 1)
        self.assertEqual(response.data["service_requests"][0]["title"], "Packaging refresh")
        self.assertNotIn("full_brand", response.data)

    def test_workspace_brand_products_lists_only_selected_brand_products(self):
        self.authenticate(self.am_user)

        response = self.client.get(self.brand_products_url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        returned_ids = {item["id"] for item in response.data}
        self.assertIn(self.brand_product.id, returned_ids)
        self.assertNotIn(self.other_brand_product.id, returned_ids)

    def test_workspace_case_create_from_existing_product(self):
        self.authenticate(self.am_user)

        response = self.client.post(
            self.case_create_url,
            {
                "source": "existing_product",
                "product_id": self.brand_product.id,
                "case_name": "AM Existing Product Case",
                "quantity": 1200,
                "eta": "2026-05-01",
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        created_case = Case.objects.get(id=response.data["case_id"])
        self.assertEqual(created_case.brand_owner, self.brand_owner)
        self.assertEqual(created_case.product, self.brand_product)
        self.assertEqual(response.data["source"], "existing_product")
        self.assertEqual(response.data["product_id"], self.brand_product.id)

    def test_workspace_case_create_from_faoud_product_clones_for_brand(self):
        self.authenticate(self.am_user)

        response = self.client.post(
            self.case_create_url,
            {
                "source": "faoud_product",
                "product_id": self.faoud_product.id,
                "case_name": "AM Faoud Product Case",
                "quantity": 800,
                "eta": "2026-05-10",
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        created_case = Case.objects.get(id=response.data["case_id"])
        created_product = Product.objects.get(id=response.data["created_product_id"])
        self.assertEqual(created_case.brand_owner, self.brand_owner)
        self.assertEqual(created_case.product, created_product)
        self.assertEqual(created_product.brand, self.brand)
        self.assertFalse(created_product.isFaoud_Product)
        self.assertEqual(created_product.parent_product, self.faoud_product)
        self.assertEqual(response.data["source"], "faoud_product")

    def test_workspace_case_create_new_product_creates_draft_case(self):
        self.authenticate(self.am_user)

        response = self.client.post(
            self.case_create_url,
            {
                "source": "new_product",
                "case_name": "Draft Product Case",
                "quantity": 500,
                "eta": "2026-05-20",
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        created_case = Case.objects.get(id=response.data["case_id"])
        self.assertEqual(created_case.brand_owner, self.brand_owner)
        self.assertIsNone(created_case.product)
        self.assertEqual(response.data["source"], "new_product")
        self.assertIsNone(response.data["product_id"])

    def test_workspace_case_create_rejects_product_from_another_brand(self):
        self.authenticate(self.am_user)

        response = self.client.post(
            self.case_create_url,
            {
                "source": "existing_product",
                "product_id": self.other_brand_product.id,
                "case_name": "Wrong Product Case",
                "quantity": 250,
                "eta": "2026-05-12",
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("does not belong", response.data["detail"])

    def test_workspace_case_create_rejects_non_faoud_product_for_faoud_source(self):
        self.authenticate(self.am_user)

        response = self.client.post(
            self.case_create_url,
            {
                "source": "faoud_product",
                "product_id": self.brand_product.id,
                "case_name": "Bad Faoud Case",
                "quantity": 250,
                "eta": "2026-05-12",
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("Only Faoud products", response.data["detail"])

    def test_workspace_case_create_rejects_brand_without_owner(self):
        ownerless_brand = Brand.objects.create(name="Ownerless")
        ownerless_case_create_url = reverse("am-brands-workspace-case-create", kwargs={"brand_id": ownerless_brand.id})
        self.authenticate(self.am_user)

        response = self.client.post(
            ownerless_case_create_url,
            {
                "source": "new_product",
                "case_name": "Ownerless Case",
                "quantity": 100,
                "eta": "2026-05-30",
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("linked brand owner", response.data["detail"])

    def test_workspace_case_endpoints_require_am(self):
        self.authenticate(self.brand_owner_user)

        products_response = self.client.get(self.brand_products_url)
        create_response = self.client.post(
            self.case_create_url,
            {
                "source": "new_product",
                "case_name": "Blocked Case",
                "quantity": 100,
                "eta": "2026-05-30",
            },
            format="json",
        )

        self.assertEqual(products_response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(create_response.status_code, status.HTTP_403_FORBIDDEN)

    def test_workspace_exposes_brand_owner_login_and_last_am_case_open(self):
        self.authenticate(self.am_user)
        LoginEvent.objects.create(user=self.brand_owner_user, role="brand_owner")
        stages_url = reverse("available-stages", kwargs={"case_id": self.normal_case.id})
        stages_response = self.client.get(stages_url)

        self.assertEqual(stages_response.status_code, status.HTTP_200_OK)
        response = self.client.get(self.detail_url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIsNotNone(response.data["brand_owner_last_login_at"])
        self.assertIsNotNone(response.data["last_case_opened_by_am_at"])

    def test_workspace_detail_includes_full_brand_only_for_privileged_am_on_request(self):
        self.authenticate(self.privileged_am_user)

        response = self.client.get(self.detail_url, {"include_full_brand": "true"})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("full_brand", response.data)
        self.assertEqual(response.data["full_brand"]["id"], self.brand.id)
        self.assertEqual(response.data["full_brand"]["name"], "Northstar")
        self.assertEqual(response.data["hidden_case_count"], 1)
        self.assertEqual(response.data["hidden_cases"][0]["id"], self.normal_case.id)
        self.assertIn("gst_certificate", response.data["full_brand"])
        self.assertIn("tm_certificate", response.data["full_brand"])
        self.assertIn("registration_certificate", response.data["full_brand"])

    def test_workspace_detail_does_not_include_full_brand_for_plain_am_even_if_requested(self):
        self.authenticate(self.am_user)

        response = self.client.get(self.detail_url, {"include_full_brand": "true"})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertNotIn("full_brand", response.data)

    def test_workspace_mutations_update_brand_owner_and_case_priority(self):
        self.authenticate(self.am_user)

        brand_response = self.client.patch(self.detail_url, {"notes": "Updated note"}, format="json")
        owner_response = self.client.patch(self.owner_update_url, {"self_onboarded": False}, format="json")
        case_response = self.client.patch(self.case_priority_url, {"priority": "priority"}, format="json")

        self.assertEqual(brand_response.status_code, status.HTTP_200_OK)
        self.assertEqual(owner_response.status_code, status.HTTP_200_OK)
        self.assertEqual(case_response.status_code, status.HTTP_200_OK)

        self.brand.refresh_from_db()
        self.brand_owner.refresh_from_db()
        self.normal_case.refresh_from_db()

        self.assertEqual(self.brand.notes, "Updated note")
        self.assertFalse(self.brand_owner.self_onboarded)
        self.assertEqual(self.normal_case.priority, "priority")

    def test_workspace_can_list_brand_owners_for_assignment(self):
        self.authenticate(self.privileged_am_user)

        response = self.client.get(self.owner_list_url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        owners = {item["id"]: item for item in response.data}
        self.assertEqual(owners[self.brand_owner.id]["brand_count"], 1)
        self.assertFalse(owners[self.brand_owner.id]["can_add_brand"])
        self.assertEqual(owners[self.other_owner.id]["brand_count"], 1)
        self.assertFalse(owners[self.other_owner.id]["can_add_brand"])

    def test_workspace_can_create_am_brand_for_owner_without_brand(self):
        self.authenticate(self.privileged_am_user)

        brandless_user = User.objects.create_user(username="brandless-owner", password="pass")
        brandless_owner = BrandOwner.objects.create(
            user=brandless_user,
            name="Brandless Owner",
            self_onboarded=True,
        )

        response = self.client.post(
            self.brand_create_url,
            {
                "brand_owner_id": brandless_owner.id,
                "name": "AM Added Brand",
                "legal_entity": "AM Added Labs",
                "country": "India",
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        created_brand = Brand.objects.get(name="AM Added Brand")
        brandless_owner.refresh_from_db()

        self.assertIn(created_brand, brandless_owner.brands.all())
        self.assertFalse(brandless_owner.self_onboarded)

    def test_workspace_brand_create_rejects_owner_with_existing_brand(self):
        self.authenticate(self.privileged_am_user)

        response = self.client.post(
            self.brand_create_url,
            {
                "brand_owner_id": self.brand_owner.id,
                "name": "Should Not Save",
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(Brand.objects.filter(name="Should Not Save").exists())

    def test_workspace_denies_brand_owner_access(self):
        self.authenticate(self.brand_owner_user)

        response = self.client.get(self.list_url)

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_workspace_hides_brand_info_for_no_brand_info_group(self):
        self.authenticate(self.no_brand_info_user)

        list_response = self.client.get(self.list_url)
        detail_response = self.client.get(self.detail_url, {"include_full_brand": "true"})

        self.assertEqual(list_response.status_code, status.HTTP_200_OK)
        self.assertEqual(detail_response.status_code, status.HTTP_200_OK)

        brand_row = next(item for item in list_response.data["brands"] if item["id"] == self.brand.id)
        self.assertIsNone(brand_row["name"])
        self.assertIsNone(brand_row["legal_entity"])
        self.assertIsNone(brand_row["country"])
        self.assertEqual(brand_row["compliance"], {"gst": False, "tm": False, "registration": False})

        self.assertIsNone(detail_response.data["brand"]["name"])
        self.assertEqual(detail_response.data["brand"]["id"], self.brand.id)
        self.assertEqual(detail_response.data["brand"]["compliance"], {"gst": False, "tm": False, "registration": False})
        self.assertIsNone(detail_response.data["owner"])
        self.assertNotIn("full_brand", detail_response.data)
        self.assertEqual(detail_response.data["cases"][0]["brand_id"], self.brand.id)
        self.assertNotIn("brand_name", detail_response.data["cases"][0])

    def test_workspace_denies_brand_mutations_for_no_brand_info_group(self):
        self.authenticate(self.no_brand_info_user)

        brand_response = self.client.patch(self.detail_url, {"notes": "Blocked"}, format="json")
        owner_response = self.client.patch(self.owner_update_url, {"self_onboarded": False}, format="json")

        self.assertEqual(brand_response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(owner_response.status_code, status.HTTP_403_FORBIDDEN)

    def test_workspace_brand_creation_tools_require_privileged_am(self):
        self.authenticate(self.am_user)

        owner_list_response = self.client.get(self.owner_list_url)
        create_response = self.client.post(
            self.brand_create_url,
            {"brand_owner_id": self.brand_owner.id, "name": "Blocked"},
            format="json",
        )

        self.assertEqual(owner_list_response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(create_response.status_code, status.HTTP_403_FORBIDDEN)
