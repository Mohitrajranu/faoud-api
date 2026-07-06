from django.forms import ValidationError
from django.utils import timezone
from django.shortcuts import render, get_object_or_404
from django.db.models import Q, Prefetch
from django.db import transaction
from collections import Counter
from datetime import datetime, timedelta
# from rest_framework.permissions import IsAuthenticated

from rest_framework import viewsets, permissions
# views.py
from rest_framework import generics

from user import permissions
from user.permissions import IsAccountManager, IsBrandOwner, IsFactoryOwner, IsPrivilegedAccountManager
from user.utils import has_no_brand_info
from utils.helper import generate_pdf
from .models import Address, Brand, Dispatch, QCEntry, PickupSlot
from .serializers import (
    AMWorkspaceBrandListSerializer,
    AMWorkspaceBrandOwnerSerializer,
    AMWorkspaceBrandOwnerOptionSerializer,
    AddressForm,
    BrandSerializer,
    DispatchSerializer,
    DispatchDeliveryTypeSerializer,
    DispatchPackingSerializer,
    DispatchDetailsSerializer,
    DispatchPickupSerializer,
    ManagementBrandDetailSerializer,
    ManagementBrandListSerializer,
    PickupSlotSerializer,
    QCEntrySerializer,
    brand_completion_percent,
)
from case.models import Case
from case.serializers_am import CaseAMListSerializer
from services.models import ServiceRequest
from services.serializers import ServiceRequestListSerializer
from product.models import Product
from product.serializers import ProductSerializer

from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from user.models import AM, BrandOwner, LoginEvent, User  # Adjust the import according to your user model
from rest_framework.exceptions import NotFound
from rest_framework.exceptions import PermissionDenied
class BrandDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, case_id):
        case = get_object_or_404(Case, id=case_id)
        brand_owner = case.brand_owner
        brand = brand_owner.brands.first()
        if not brand:
            raise NotFound("This case's brand owner does not have a brand.")

        # Serialize the brand data
        serializer = BrandSerializer(brand, context={'request': request})
        return Response(serializer.data)

class BrandViewSet(viewsets.ModelViewSet):
    serializer_class = BrandSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        user = self.request.user

        # Get the BrandOwner associated with the user
        try:
            brand_owner = user.brandowner
        except BrandOwner.DoesNotExist:
            return Brand.objects.none()  # User is not a BrandOwner

        # Return brands associated with this BrandOwner
        return brand_owner.brands.all()

    def perform_create(self, serializer):
        user = self.request.user

        # Get the BrandOwner associated with the user
        try:
            brand_owner = user.brandowner
        except BrandOwner.DoesNotExist:
            raise PermissionDenied("User is not associated with any BrandOwner.")

        brand = serializer.save()
        # Associate the new Brand with the BrandOwner
        brand_owner.brands.add(brand)
        brand_owner.save()

class BrandCreateView(generics.CreateAPIView):
    serializer_class = BrandSerializer
    permission_classes = [IsAuthenticated]

    def perform_create(self, serializer):
        user = self.request.user

        # Get the BrandOwner associated with the user
        try:
            brand_owner = user.brandowner
        except BrandOwner.DoesNotExist:
            raise PermissionDenied("User is not associated with any BrandOwner.")

        brand = serializer.save()
        # Associate the new Brand with the BrandOwner
        brand_owner.brands.add(brand)
        brand_owner.save()

class BrandUpdateView(generics.UpdateAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = BrandSerializer

    def get_object(self):
        user = self.request.user
        try:
            brand_owner = user.brandowner
        except BrandOwner.DoesNotExist:
            raise PermissionDenied("User is not associated with any BrandOwner.")

        brand_id = self.kwargs.get('brand_id')
        return get_object_or_404(brand_owner.brands, id=brand_id)

    def patch(self, request, *args, **kwargs):
        try:
            return self.partial_update(request, *args, **kwargs)
        except ValidationError as e:
            return Response({"message": "Validation error", "errors": e.detail}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"message": "Error updating brand", "details": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class ManagementBrandAnalyticsMixin:
    stale_days = 14
    low_completion_threshold = 70

    def get_stale_cutoff(self):
        return timezone.now() - timedelta(days=self.stale_days)

    def get_queryset(self):
        search = (self.request.query_params.get("search") or "").strip()
        queryset = Brand.objects.all().prefetch_related(
            Prefetch(
                "brand_owners__case_set",
                queryset=Case.objects.exclude(active=2).prefetch_related(
                    "am",
                    "progress_stages__stage",
                    "case_operational_statuses__status",
                ),
            ),
            "brand_owners",
        )
        if search:
            queryset = queryset.filter(
                Q(name__icontains=search)
                | Q(website__icontains=search)
                | Q(legal_entity__icontains=search)
                | Q(country__icontains=search)
            ).distinct()
        return queryset

    def _brand_cases(self, brand):
        seen = set()
        cases = []
        for owner in brand.brand_owners.all():
            for case in owner.case_set.all():
                if case.id in seen:
                    continue
                seen.add(case.id)
                cases.append(case)
        return cases

    def _case_payload(self, case):
        completed = [progress for progress in case.progress_stages.all() if progress.completion_date is not None]
        if completed:
            completed.sort(key=lambda progress: progress.order_in_timeline)
            current_stage = completed[-1].stage.name
        else:
            current_stage = "Not Started"

        ops_links = list(case.case_operational_statuses.all())
        if ops_links:
            in_process = sum(1 for link in ops_links if link.state == link.IN_PROCESS)
            done = sum(1 for link in ops_links if link.state == link.DONE)
            operations_stage = f"{in_process} in process • {done} done"
        else:
            operations_stage = None

        return {
            "id": case.id,
            "name": case.name,
            "category": case.category,
            "color": case.color,
            "created_at": case.created_at,
            "updated_at": case.updated_at,
            "eta": case.eta,
            "assigned_am_names": [am.name for am in case.am.all()],
            "current_stage": current_stage,
            "operations_stage": operations_stage,
            "is_stale": case.updated_at < self.get_stale_cutoff(),
        }

    def _brand_metrics(self, brand):
        cases = self._brand_cases(brand)
        active_cases = [case for case in cases if case.active == 0]
        archived_cases = [case for case in cases if case.active == 1]
        stale_cutoff = self.get_stale_cutoff()
        stale_active_cases = [case for case in active_cases if case.updated_at < stale_cutoff]
        unassigned_active_cases = [case for case in active_cases if case.am.count() == 0]
        latest_case_update_at = max((case.updated_at for case in cases), default=None)

        category_counts = Counter(case.category for case in cases)
        completion = brand_completion_percent(brand)

        has_gst = bool(getattr(brand, "gst_certificate", None))
        has_tm = bool(getattr(brand, "tm_certificate", None))
        has_registration = bool(getattr(brand, "registration_certificate", None))

        health_flags = []
        if not has_gst:
            health_flags.append("missing_gst")
        if not has_tm:
            health_flags.append("missing_tm")
        if not has_registration:
            health_flags.append("missing_registration")
        if not active_cases:
            health_flags.append("no_active_cases")
        if stale_active_cases:
            health_flags.append("stale_cases")
        if unassigned_active_cases:
            health_flags.append("unassigned_cases")
        if completion < self.low_completion_threshold:
            health_flags.append("low_completion")

        base = {
            "id": brand.id,
            "name": brand.name,
            "country": brand.country,
            "website": brand.website,
            "legal_entity": brand.legal_entity,
            "created_at": brand.created_at,
            "updated_at": brand.updated_at,
            "completion": completion,
            "has_gst_certificate": has_gst,
            "has_tm_certificate": has_tm,
            "has_registration_certificate": has_registration,
            "active_case_count": len(active_cases),
            "archived_case_count": len(archived_cases),
            "total_non_deleted_case_count": len(cases),
            "stale_active_case_count": len(stale_active_cases),
            "unassigned_active_case_count": len(unassigned_active_cases),
            "latest_case_update_at": latest_case_update_at,
            "health_flags": health_flags,
        }
        return {
            "brand": base,
            "analysis_summary": {
                "active_case_count": len(active_cases),
                "archived_case_count": len(archived_cases),
                "total_non_deleted_case_count": len(cases),
                "stale_active_case_count": len(stale_active_cases),
                "unassigned_active_case_count": len(unassigned_active_cases),
                "latest_case_update_at": latest_case_update_at,
                "primary_case_categories": [
                    {"category": category, "count": count}
                    for category, count in category_counts.most_common()
                ],
            },
            "active_cases": [self._case_payload(case) for case in sorted(active_cases, key=lambda item: item.updated_at, reverse=True)],
            "archived_cases_count": len(archived_cases),
        }

    def _apply_filters(self, items):
        has_active_cases = self.request.query_params.get("has_active_cases")
        if has_active_cases in {"true", "false"}:
            expected = has_active_cases == "true"
            items = [item for item in items if (item["brand"]["active_case_count"] > 0) == expected]

        stale_only = self.request.query_params.get("stale_only")
        if stale_only == "true":
            items = [item for item in items if item["brand"]["stale_active_case_count"] > 0]

        compliance = self.request.query_params.get("compliance")
        if compliance == "complete":
            items = [
                item for item in items
                if item["brand"]["has_gst_certificate"]
                and item["brand"]["has_tm_certificate"]
                and item["brand"]["has_registration_certificate"]
            ]
        elif compliance == "missing_gst":
            items = [item for item in items if not item["brand"]["has_gst_certificate"]]
        elif compliance == "missing_tm":
            items = [item for item in items if not item["brand"]["has_tm_certificate"]]
        elif compliance == "missing_registration":
            items = [item for item in items if not item["brand"]["has_registration_certificate"]]
        elif compliance == "incomplete_any":
            items = [
                item for item in items
                if not (
                    item["brand"]["has_gst_certificate"]
                    and item["brand"]["has_tm_certificate"]
                    and item["brand"]["has_registration_certificate"]
                )
            ]

        return items

    def _apply_ordering(self, items):
        ordering = self.request.query_params.get("ordering") or "-latest_case_update_at"
        descending = ordering.startswith("-")
        key = ordering[1:] if descending else ordering

        sort_keys = {
            "name": lambda item: (item["brand"]["name"] or "").lower(),
            "created_at": lambda item: item["brand"]["created_at"],
            "active_case_count": lambda item: item["brand"]["active_case_count"],
            "completion": lambda item: item["brand"]["completion"],
            "latest_case_update_at": lambda item: item["brand"]["latest_case_update_at"] or timezone.make_aware(datetime.min),
        }
        return sorted(items, key=sort_keys.get(key, sort_keys["latest_case_update_at"]), reverse=descending)


class ManagementBrandListView(ManagementBrandAnalyticsMixin, APIView):
    permission_classes = [IsPrivilegedAccountManager]

    def get(self, request):
        items = [self._brand_metrics(brand) for brand in self.get_queryset()]
        items = self._apply_filters(items)
        items = self._apply_ordering(items)
        payload = [item["brand"] for item in items]
        serializer = ManagementBrandListSerializer(payload, many=True)
        return Response(serializer.data)


class ManagementBrandDetailView(ManagementBrandAnalyticsMixin, APIView):
    permission_classes = [IsPrivilegedAccountManager]

    def get(self, request, brand_id):
        brand = get_object_or_404(self.get_queryset(), pk=brand_id)
        payload = self._brand_metrics(brand)
        serializer = ManagementBrandDetailSerializer(payload, context={"stale_cutoff": self.get_stale_cutoff()})
        return Response(serializer.data)


class AMBrandsWorkspaceMixin:
    stale_days = 14
    low_completion_threshold = 70
    priority_weights = {
        "explicit_priority": 100,
        "days_since_am_touch": 60,
        "days_since_bo_login": -55,
        "color_red": 20,
        "color_black": 12,
        "color_green": 6,
        "recent_3_days": 18,
        "recent_7_days": 10,
        "recent_14_days": 4,
        "stale_case": 10,
        "onboarding_case": 8,
        "ops_activity": 5,
    }

    def _am(self):
        return get_object_or_404(AM, user=self.request.user)

    def _stale_cutoff(self):
        return timezone.now() - timedelta(days=self.stale_days)

    def _brand_queryset(self):
        queryset = Brand.objects.all().distinct()

        brand_search = (self.request.query_params.get("brand_search") or "").strip()
        if brand_search:
            search_filter = (
                Q(name__icontains=brand_search)
                | Q(website__icontains=brand_search)
                | Q(legal_entity__icontains=brand_search)
                | Q(country__icontains=brand_search)
                | Q(notes__icontains=brand_search)
                | Q(brand_owners__name__icontains=brand_search)
                | Q(brand_owners__contact_email__icontains=brand_search)
                | Q(brand_owners__contact_phone__icontains=brand_search)
            )
            if brand_search.isdigit():
                search_filter |= Q(id=int(brand_search))

            queryset = queryset.filter(search_filter).distinct()

        return queryset.prefetch_related("brand_owners", "brand_owners__user")

    def _brand_owners(self, brand):
        return list(brand.brand_owners.select_related("user").all().order_by("id"))

    def _primary_brand_owner(self, brand):
        owners = self._brand_owners(brand)
        return owners[0] if owners else None

    def _is_privileged_am(self):
        return self.request.user.groups.filter(name__in=["superAM", "MNGMNT"]).exists()

    def _can_edit_brand_data(self, brand):
        return self._is_privileged_am() or brand_completion_percent(brand) < self.low_completion_threshold

    def _include_full_brand(self, brand):
        requested = str(self.request.query_params.get("include_full_brand", "")).lower()
        return requested in {"true", "1"} and self._is_privileged_am() and not has_no_brand_info(self.request.user)

    def _brand_summary_payload(self, brand):
        if has_no_brand_info(self.request.user):
            return {
                "id": brand.id,
                "name": None,
                "legal_entity": None,
                "completion": None,
                "country": None,
                "notes": None,
                "brand_owner_last_login_at": None,
                "last_case_opened_by_am_at": None,
                "compliance": {
                    "gst": bool(brand.gst_certificate) if brand.gst_certificate is not None else False,
                    "tm": bool(brand.tm_certificate) if brand.tm_certificate is not None else False,
                    "registration": bool(brand.registration_certificate) if brand.registration_certificate is not None else False,
                },
            }
        return {
            "id": brand.id,
            "name": brand.name,
            "legal_entity": brand.legal_entity,
            "completion": brand_completion_percent(brand),
            "country": brand.country,
            "notes": brand.notes,
            "brand_owner_last_login_at": self._brand_owner_last_login_at(brand),
            "last_case_opened_by_am_at": self._brand_last_case_opened_by_am_at(brand),
            "compliance": {
                "gst": bool(brand.gst_certificate) if brand.gst_certificate is not None else False,
                "tm": bool(brand.tm_certificate) if brand.tm_certificate is not None else False,
                "registration": bool(brand.registration_certificate) if brand.registration_certificate is not None else False,
            },
        }

    def _brand_owner_last_login_at(self, brand):
        owners = self._brand_owners(brand)
        timestamps = [self._brand_owner_last_login_at_for_owner(owner) for owner in owners]
        timestamps = [timestamp for timestamp in timestamps if timestamp]
        return max(timestamps) if timestamps else None

    def _brand_last_case_opened_by_am_at(self, brand):
        timestamps = [
            case.last_opened_by_am_at
            for case in self._all_brand_cases_queryset(brand)
            if case.last_opened_by_am_at
        ]
        return max(timestamps) if timestamps else None

    def _all_brand_cases_queryset(self, brand):
        owners = self._brand_owners(brand)
        return (
            Case.objects.filter(brand_owner__in=owners)
            .exclude(active=2)
            .select_related("brand_owner", "product", "product__subcategory", "product__subcategory__category")
            .prefetch_related("am", "progress_stages__stage", "case_operational_statuses__status", "brand_owner__brands")
            .distinct()
            .order_by("-updated_at", "-start_date")
        )

    def _brand_cases_queryset(self, brand):
        am = self._am()
        return (
            self._all_brand_cases_queryset(brand)
            .filter(am=am)
            .distinct()
            .order_by("-updated_at", "-start_date")
        )

    def _brand_service_requests_queryset(self, brand):
        owners = self._brand_owners(brand)
        users = [owner.user for owner in owners if owner.user_id]
        return (
            ServiceRequest.objects.filter(user__in=users)
            .select_related("offering", "payment", "internal_owner")
            .order_by("-updated_at", "-created_at")
        )

    def _service_request_status_summary(self, service_requests):
        status_counts = Counter(request.status for request in service_requests)
        return dict(sorted(status_counts.items()))

    def _brand_last_interacted_at(self, cases, service_requests):
        timestamps = [case.updated_at for case in cases if case.updated_at] + [
            request.updated_at for request in service_requests if request.updated_at
        ]
        return max(timestamps) if timestamps else None

    def _brand_health_flags(self, active_cases, service_requests, last_interacted_at):
        flags = []
        if not active_cases:
            flags.append("no_active_cases")
        if any(case.updated_at < self._stale_cutoff() for case in active_cases):
            flags.append("stale_cases")
        if service_requests and not active_cases:
            flags.append("service_only_interest")
        if last_interacted_at and last_interacted_at < self._stale_cutoff():
            flags.append("no_recent_movement")
        return flags

    def _apply_case_search(self, queryset, case_search):
        case_search = (case_search or "").strip()
        if not case_search:
            return queryset

        search_filter = (
            Q(name__icontains=case_search)
            | Q(category__icontains=case_search)
            | Q(brand_owner__name__icontains=case_search)
            | Q(brand_owner__brands__name__icontains=case_search)
            | Q(progress_stages__stage__name__icontains=case_search)
        )
        if case_search.isdigit():
            search_filter |= Q(id=int(case_search))

        return queryset.filter(search_filter).distinct()

    def _filter_priority_cases(self, queryset):
        params = self.request.query_params
        queryset = self._apply_case_search(queryset, params.get("case_search"))

        if params.get("priority_only") == "true":
            queryset = queryset.filter(priority="priority")

        color = (params.get("color") or "").strip()
        if color:
            queryset = queryset.filter(color=color)

        category = (params.get("category") or "").strip()
        if category:
            queryset = queryset.filter(category=category)

        if params.get("stale_only") == "true":
            queryset = queryset.filter(updated_at__lt=self._stale_cutoff())

        recent_window = (params.get("recent_activity_window") or "").strip()
        if recent_window.isdigit():
            queryset = queryset.filter(updated_at__gte=timezone.now() - timedelta(days=int(recent_window)))

        return queryset

    def _workspace_cases_queryset(self):
        am = self._am()
        queryset = (
            Case.objects.filter(am=am, active__in=[0, 1])
            .select_related("brand_owner", "product", "product__subcategory", "product__subcategory__category")
            .prefetch_related("am", "progress_stages__stage", "case_operational_statuses__status", "brand_owner__brands")
            .distinct()
        )
        return self._filter_priority_cases(queryset)

    def _priority_case_score(self, case):
        weights = self.priority_weights
        age_days = max((timezone.now() - case.updated_at).days, 0) if case.updated_at else 999
        days_since_am_touch = (
            max((timezone.now() - case.last_opened_by_am_at).days, 0)
            if case.last_opened_by_am_at
            else 0
        )
        brand_owner_last_login_at = self._brand_owner_last_login_at_for_owner(case.brand_owner)
        days_since_bo_login = (
            max((timezone.now() - brand_owner_last_login_at).days, 0)
            if brand_owner_last_login_at
            else 0
        )

        score = 0
        score += weights["explicit_priority"] if case.priority == "priority" else 0
        score += weights["days_since_am_touch"] * days_since_am_touch
        score += weights["days_since_bo_login"] * days_since_bo_login

        if case.color == "red":
            score += weights["color_red"]
        elif case.color == "black":
            score += weights["color_black"]
        elif case.color == "green":
            score += weights["color_green"]

        if age_days <= 3:
            score += weights["recent_3_days"]
        elif age_days <= 7:
            score += weights["recent_7_days"]
        elif age_days <= 14:
            score += weights["recent_14_days"]

        if case.updated_at and case.updated_at < self._stale_cutoff():
            score += weights["stale_case"]
        if case.category == "onboarding":
            score += weights["onboarding_case"]
        if case.case_operational_statuses.exists():
            score += weights["ops_activity"]

        return score

    def _brand_owner_last_login_at_for_owner(self, owner):
        if not owner or not getattr(owner, "user_id", None):
            return None

        return (
            LoginEvent.objects.filter(user_id=owner.user_id, role="brand_owner")
            .order_by("-created_at")
            .values_list("created_at", flat=True)
            .first()
        )

    def _priority_cases_queryset(self):
        return self._workspace_cases_queryset().filter(active=0).exclude(priority__in=["inactive", "dispatched"])

    def _brandless_cases_queryset(self):
        return self._workspace_cases_queryset().filter(brand_owner__brands__isnull=True).distinct()

    def _brand_row_payload(self, brand):
        primary_owner = self._primary_brand_owner(brand)
        visible_cases = list(self._brand_cases_queryset(brand))
        all_cases = list(self._all_brand_cases_queryset(brand))
        active_cases = [case for case in all_cases if case.active == 0]
        archived_cases = [case for case in all_cases if case.active == 1]
        service_requests = list(self._brand_service_requests_queryset(brand))
        last_interacted_at = self._brand_last_interacted_at(all_cases, service_requests)
        hidden_cases = self._hidden_case_payloads(all_cases, visible_cases)

        return {
            "id": brand.id,
            "name": None if has_no_brand_info(self.request.user) else brand.name,
            "owner_name": None if has_no_brand_info(self.request.user) else (primary_owner.name if primary_owner else None),
            "legal_entity": None if has_no_brand_info(self.request.user) else brand.legal_entity,
            "compliance": {
                "gst": bool(brand.gst_certificate) if brand.gst_certificate is not None else False,
                "tm": bool(brand.tm_certificate) if brand.tm_certificate is not None else False,
                "registration": bool(brand.registration_certificate) if brand.registration_certificate is not None else False,
            },
            "country": None if has_no_brand_info(self.request.user) else brand.country,
            "last_interacted_at": last_interacted_at,
            "brand_owner_last_login_at": None if has_no_brand_info(self.request.user) else self._brand_owner_last_login_at(brand),
            "last_case_opened_by_am_at": None if has_no_brand_info(self.request.user) else self._brand_last_case_opened_by_am_at(brand),
            "active_case_count": len(active_cases),
            "archived_case_count": len(archived_cases),
            "total_case_count": len(all_cases),
            "service_request_count": len(service_requests),
            "service_request_status_summary": self._service_request_status_summary(service_requests),
            "self_onboarded": primary_owner.self_onboarded if primary_owner else True,
            "health_flags": self._brand_health_flags(active_cases, service_requests, last_interacted_at),
            "hidden_case_count": len(hidden_cases),
            "hidden_cases": hidden_cases,
        }

    def _brand_detail_payload(self, brand):
        primary_owner = self._primary_brand_owner(brand)
        visible_cases_queryset = self._apply_case_search(
            self._brand_cases_queryset(brand), self.request.query_params.get("case_search")
        )
        all_cases = list(self._all_brand_cases_queryset(brand))
        visible_cases = list(visible_cases_queryset)
        active_cases = [case for case in all_cases if case.active == 0]
        archived_cases = [case for case in all_cases if case.active == 1]
        service_requests = list(self._brand_service_requests_queryset(brand))
        last_interacted_at = self._brand_last_interacted_at(all_cases, service_requests)
        hidden_cases = self._hidden_case_payloads(all_cases, visible_cases)
        owner_payload = None if has_no_brand_info(self.request.user) else (
            AMWorkspaceBrandOwnerSerializer(primary_owner).data if primary_owner else None
        )

        payload = {
            "brand": self._brand_summary_payload(brand),
            "owner": owner_payload,
            "last_interacted_at": last_interacted_at,
            "active_case_count": len(active_cases),
            "archived_case_count": len(archived_cases),
            "total_case_count": len(all_cases),
            "visible_case_count": len(visible_cases),
            "brand_owner_last_login_at": None if has_no_brand_info(self.request.user) else self._brand_owner_last_login_at(brand),
            "last_case_opened_by_am_at": None if has_no_brand_info(self.request.user) else self._brand_last_case_opened_by_am_at(brand),
            "service_request_count": len(service_requests),
            "service_request_status_summary": self._service_request_status_summary(service_requests),
            "health_flags": self._brand_health_flags(active_cases, service_requests, last_interacted_at),
            "hidden_case_count": len(hidden_cases),
            "hidden_cases": hidden_cases,
            "cases": CaseAMListSerializer(visible_cases, many=True, context={"request": self.request}).data,
            "service_requests": ServiceRequestListSerializer(service_requests[:10], many=True).data,
        }
        if self._include_full_brand(brand):
            payload["full_brand"] = BrandSerializer(brand, context={"request": self.request}).data
        return payload

    def _hidden_case_payloads(self, all_cases, visible_cases):
        if not self._is_privileged_am():
            return []

        visible_case_ids = {case.id for case in visible_cases}
        hidden_cases = []
        for case in all_cases:
            if case.id in visible_case_ids:
                continue
            assigned_am_names = [am.name for am in case.am.all()]
            hidden_cases.append(
                {
                    "id": case.id,
                    "name": case.name,
                    "assigned_am_names": assigned_am_names or ["None"],
                }
            )
        return hidden_cases


class AMBrandsWorkspaceListView(AMBrandsWorkspaceMixin, APIView):
    permission_classes = [IsAccountManager]

    def get(self, request):
        brands = [self._brand_row_payload(brand) for brand in self._brand_queryset().order_by("name")]
        priority_cases = list(self._priority_cases_queryset())
        brandless_cases = list(self._brandless_cases_queryset())
        priority_cases.sort(
            key=lambda case: (self._priority_case_score(case), case.updated_at or timezone.make_aware(datetime.min)),
            reverse=True,
        )

        return Response(
            {
                "priority_cases": CaseAMListSerializer(
                    priority_cases[:24], many=True, context={"request": request}
                ).data,
                "brandless_cases": CaseAMListSerializer(
                    brandless_cases, many=True, context={"request": request}
                ).data,
                "brands": AMWorkspaceBrandListSerializer(brands, many=True).data,
                "filters": {
                    "categories": sorted({case.category for case in priority_cases if case.category}),
                    "colors": [choice[0] for choice in Case.COLOR_CHOICES],
                    "recent_activity_windows": [3, 7, 14, 30],
                },
            }
        )


class AMBrandsWorkspaceBrandOwnerListView(APIView):
    permission_classes = [IsPrivilegedAccountManager]

    def get(self, request):
        owners = (
            BrandOwner.objects.select_related("user")
            .prefetch_related("brands")
            .order_by("name", "id")
        )

        payload = [
            {
                "id": owner.id,
                "name": owner.name,
                "contact_phone": owner.contact_phone,
                "contact_email": owner.contact_email,
                "self_onboarded": owner.self_onboarded,
                "brand_count": owner.brands.count(),
                "can_add_brand": owner.brands.count() == 0,
            }
            for owner in owners
        ]
        return Response(AMWorkspaceBrandOwnerOptionSerializer(payload, many=True).data)


class AMBrandsWorkspaceBrandCreateView(AMBrandsWorkspaceMixin, APIView):
    permission_classes = [IsPrivilegedAccountManager]
    parser_classes = [JSONParser, MultiPartParser, FormParser]

    def post(self, request):
        owner_id = request.data.get("brand_owner_id")
        if not owner_id:
            return Response({"detail": "brand_owner_id is required."}, status=400)

        owner = get_object_or_404(BrandOwner.objects.prefetch_related("brands"), pk=owner_id)
        if owner.brands.exists():
            return Response({"detail": "This brand owner already has a brand."}, status=400)

        serializer = BrandSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)

        with transaction.atomic():
            brand = Brand(**serializer.validated_data)
            brand._changed_by = request.user
            brand.save()
            owner.brands.add(brand)
            if owner.self_onboarded:
                owner.self_onboarded = False
                owner.save(update_fields=["self_onboarded"])

        return Response(
            {
                "brand": self._brand_summary_payload(brand),
                "owner": AMWorkspaceBrandOwnerSerializer(owner).data,
            },
            status=201,
        )


class AMBrandsWorkspaceBrandDetailView(AMBrandsWorkspaceMixin, APIView):
    permission_classes = [IsAccountManager]

    def get_object(self, brand_id):
        return get_object_or_404(self._brand_queryset(), pk=brand_id)

    def get(self, request, brand_id):
        brand = self.get_object(brand_id)
        payload = self._brand_detail_payload(brand)
        return Response(payload)

    def patch(self, request, brand_id):
        brand = self.get_object(brand_id)
        if has_no_brand_info(request.user):
            raise PermissionDenied("You do not have access to update brand information.")
        notes = request.data.get("notes")
        if notes is None:
            return Response({"detail": "notes is required."}, status=400)

        brand.notes = notes
        brand.save(update_fields=["notes", "updated_at"])
        return Response({"id": brand.id, "notes": brand.notes}, status=200)


class AMBrandsWorkspaceBrandEditView(AMBrandsWorkspaceMixin, APIView):
    permission_classes = [IsAccountManager]
    parser_classes = [JSONParser, MultiPartParser, FormParser]

    def _serializer_context(self, request):
        return {
            "request": request,
            "allow_plain_am_edit_view": True,
        }

    def get_object(self, brand_id):
        return get_object_or_404(self._brand_queryset(), pk=brand_id)

    def get(self, request, brand_id):
        brand = self.get_object(brand_id)
        if has_no_brand_info(request.user):
            raise PermissionDenied("You do not have access to brand information.")
        if not self._can_edit_brand_data(brand):
            raise PermissionDenied("Only privileged AMs can edit this brand once completion reaches 70%.")
        return Response(BrandSerializer(brand, context=self._serializer_context(request)).data)

    def patch(self, request, brand_id):
        brand = self.get_object(brand_id)
        if has_no_brand_info(request.user):
            raise PermissionDenied("You do not have access to update brand information.")
        if not self._can_edit_brand_data(brand):
            raise PermissionDenied("Only privileged AMs can edit this brand once completion reaches 70%.")

        serializer = BrandSerializer(brand, data=request.data, partial=True, context=self._serializer_context(request))
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(BrandSerializer(brand, context=self._serializer_context(request)).data, status=200)


class AMBrandsWorkspaceBrandOwnerUpdateView(AMBrandsWorkspaceMixin, APIView):
    permission_classes = [IsAccountManager]

    def patch(self, request, owner_id):
        if has_no_brand_info(request.user):
            raise PermissionDenied("You do not have access to update brand owner information.")
        owner = get_object_or_404(BrandOwner, pk=owner_id)
        visible_brand_ids = set(self._brand_queryset().values_list("id", flat=True))
        if not owner.brands.filter(id__in=visible_brand_ids).exists():
            raise PermissionDenied("You do not have access to this brand owner.")

        if "self_onboarded" not in request.data:
            return Response({"detail": "self_onboarded is required."}, status=400)

        raw_value = request.data.get("self_onboarded")
        if isinstance(raw_value, bool):
            owner.self_onboarded = raw_value
        elif str(raw_value).lower() in {"true", "1"}:
            owner.self_onboarded = True
        elif str(raw_value).lower() in {"false", "0"}:
            owner.self_onboarded = False
        else:
            return Response({"detail": "self_onboarded must be a boolean."}, status=400)
        owner.save(update_fields=["self_onboarded"])
        return Response({"id": owner.id, "self_onboarded": owner.self_onboarded}, status=200)


class AMBrandsWorkspaceBrandProductsView(AMBrandsWorkspaceMixin, APIView):
    permission_classes = [IsAccountManager]

    def get(self, request, brand_id):
        brand = get_object_or_404(self._brand_queryset(), pk=brand_id)
        products = (
            Product.objects.filter(brand=brand)
            .select_related("category", "subcategory", "brand")
            .prefetch_related("documents")
            .order_by("-created_at", "-id")
        )
        return Response(ProductSerializer(products, many=True, context={"request": request}).data)


class AMBrandsWorkspaceCaseCreateView(AMBrandsWorkspaceMixin, APIView):
    permission_classes = [IsAccountManager]

    def _get_brand_and_owner(self, brand_id):
        brand = get_object_or_404(self._brand_queryset(), pk=brand_id)
        owner = self._primary_brand_owner(brand)
        if not owner:
            raise ValidationError("This brand does not have a linked brand owner.")
        return brand, owner

    def _validate_payload(self, request):
        source = request.data.get("source")
        case_name = (request.data.get("case_name") or "").strip()
        quantity = request.data.get("quantity")
        eta = request.data.get("eta")

        if source not in {"existing_product", "faoud_product", "new_product"}:
            raise ValidationError("source must be existing_product, faoud_product, or new_product.")
        if not case_name:
            raise ValidationError("case_name is required.")
        if quantity in [None, ""]:
            raise ValidationError("quantity is required.")
        if not eta:
            raise ValidationError("eta is required.")

        return source, case_name, quantity, eta

    def post(self, request, brand_id):
        try:
            brand, brand_owner = self._get_brand_and_owner(brand_id)
            source, case_name, quantity, eta = self._validate_payload(request)
        except ValidationError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        product = None
        created_product = None

        if source == "existing_product":
            product_id = request.data.get("product_id")
            if not product_id:
                return Response({"detail": "product_id is required for existing_product."}, status=status.HTTP_400_BAD_REQUEST)
            try:
                product = Product.objects.get(id=product_id, brand=brand)
            except Product.DoesNotExist:
                return Response(
                    {"detail": "This product does not belong to the selected brand."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        elif source == "faoud_product":
            product_id = request.data.get("product_id")
            if not product_id:
                return Response({"detail": "product_id is required for faoud_product."}, status=status.HTTP_400_BAD_REQUEST)
            try:
                faoud_product = Product.objects.get(id=product_id)
            except Product.DoesNotExist:
                return Response({"detail": "Product not found."}, status=status.HTTP_404_NOT_FOUND)

            if not faoud_product.isFaoud_Product:
                return Response(
                    {"detail": "Only Faoud products can be used for this source."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            try:
                from product.services import ProductCloningService
                with transaction.atomic():
                    case = Case.objects.create(
                        brand_owner=brand_owner,
                        quantity=quantity,
                        eta=eta,
                        name=case_name,
                        category="npd_without",
                    )
                    created_product = ProductCloningService.clone_product_for_case(
                        original_product=faoud_product,
                        case=case,
                        created_by_user=request.user,
                    )
                    created_product.brand = brand
                    created_product.save(update_fields=["brand"])
                    case.product = created_product
                    case.save(update_fields=["product"])
            except Exception as exc:
                return Response(
                    {"detail": f"Failed to clone Faoud product: {exc}"},
                    status=status.HTTP_500_INTERNAL_SERVER_ERROR,
                )

            return Response(
                {
                    "case_id": case.id,
                    "product_id": created_product.id,
                    "created_product_id": created_product.id,
                    "source": source,
                },
                status=status.HTTP_201_CREATED,
            )

        case = Case.objects.create(
            brand_owner=brand_owner,
            product=product,
            quantity=quantity,
            eta=eta,
            name=case_name,
            category="npd_without",
        )

        return Response(
            {
                "case_id": case.id,
                "product_id": product.id if product else None,
                "created_product_id": created_product.id if created_product else None,
                "source": source,
            },
            status=status.HTTP_201_CREATED,
        )

class MenuView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        user = request.user

        # Example: Role-based menu configuration
        if hasattr(user, 'brandowner'):
            menu = [
                {"label": "My Dashboard", "icon": "ShoppingBagIcon", "link": "/dashboard"},
                {"label": "Transaction", "icon": "DocumentIcon", "link": "/brand-owner/transactions"},
                {"label": "Brand", "icon": "StarIcon", "link": "/dashboard/brand-owner/brand"},
                {"label":"Products","icon":"ShoppingBagIcon","link":"/dashboard/brand-owner/products"},
                {"label":"Service Requests","icon":"InboxIcon","link":"/dashboard/brand-owner/service-requests"},
            ]
        elif hasattr(user, 'am'):
            menu = [
                {"label": "Dashboard", "icon": "HomeIcon", "link": "/dashboard"},
                {"label": "Brands Workspace", "icon": "BuildingLibraryIcon", "link": "/dashboard/account-manager/brands-workspace"},
                *(
                    [{"label": "Add Brand", "icon": "PlusCircleIcon", "link": "/dashboard/account-manager/brand/new"}]
                    if request.user.groups.filter(name__in=["superAM", "MNGMNT"]).exists()
                    else []
                ),
                {"label": "Factory List", "icon": "BuildingOffice2Icon", "link": "/dashboard/account-manager/factory-list"},
                {"label": "Faoud Products", "icon": "ShoppingBagIcon", "link": "/dashboard/account-manager/faoud-products"},
                {"label": "Leads Inbox", "icon": "InboxIcon", "link": "/dashboard/account-manager/leads"},
                {"label": "Login Details", "icon": "StarIcon", "link": "/dashboard/account-manager/logins"},
                {"label": "Service Requests", "icon": "InboxIcon", "link": "/dashboard/account-manager/service-requests"},
            ]
        else:
            # Default or other roles
            menu = [
                {"label": "Dashboard", "icon": "HomeIcon", "link": "/dashboard"},
                {"label": "Factory", "icon": "BuildingOffice2Icon", "link": "/dashboard/factory-owner/factory"},
            ]

        return Response(menu) 


from rest_framework.views import APIView
from rest_framework import status
from rest_framework.response import Response
from user.permissions import IsAccountManager
from .models import Brief
from .serializers import BriefSerializer
from case.models import Case
from product.models import Product

class BriefCreateView(APIView):
    permission_classes = [IsAccountManager]

    def post(self, request):
        serializer = BriefSerializer(data=request.data)
        if serializer.is_valid():
            case_id = request.data.get('case')
            case = Case.objects.filter(id=case_id).first()
            if not case:
                return Response({"error": "Case not found"}, status=status.HTTP_404_NOT_FOUND)

        

            brief = serializer.save(case=case)
            return Response(BriefSerializer(brief).data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class BriefDetailView(APIView):
    permission_classes = [IsAccountManager]

    def get(self, request, brief_id):
        try:
            brief = Brief.objects.get(id=brief_id)
            serializer = BriefSerializer(brief)
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Brief.DoesNotExist:
            return Response({"error": "Brief not found"}, status=status.HTTP_404_NOT_FOUND)

    def put(self, request, brief_id):
        try:
            brief = Brief.objects.get(id=brief_id)
        except Brief.DoesNotExist:
            return Response({"error": "Brief not found"}, status=status.HTTP_404_NOT_FOUND)

        serializer = BriefSerializer(brief, data=request.data, partial=True)
        if serializer.is_valid():
            case_id = request.data.get('case')
            if case_id:
                case = Case.objects.filter(id=case_id).first()
                if not case:
                    return Response({"error": "Case not found"}, status=status.HTTP_404_NOT_FOUND)
                brief.case = case

            product_id = request.data.get('product')
            if product_id:
                product = Product.objects.filter(id=product_id).first()
                if not product:
                    return Response({"error": "Product not found"}, status=status.HTTP_404_NOT_FOUND)
                brief.product = product

            brief.save()
            return Response(serializer.data, status=status.HTTP_200_OK)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    def delete(self, request, brief_id):
        try:
            brief = Brief.objects.get(id=brief_id)
            brief.delete()
            return Response(status=status.HTTP_204_NO_CONTENT)
        except Brief.DoesNotExist:
            return Response({"error": "Brief not found"}, status=status.HTTP_404_NOT_FOUND)
        
class BriefListView(APIView):
    permission_classes = [IsAccountManager]

    def get(self, request, case_id):
        try:
            case = Case.objects.get(id=case_id)
            briefs = Brief.objects.filter(case=case)
            serializer = BriefSerializer(briefs, many=True)
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Case.DoesNotExist:
            return Response({"error": "Case not found"}, status=status.HTTP_404_NOT_FOUND)


from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from django.shortcuts import get_object_or_404
from .models import Case, Document
from .serializers import DocumentSerializer

# Upload a new document (PI, FPI, PO, FPO)
class UploadDocumentView(APIView):
    def post(self, request, case_id, document_type):
        case = get_object_or_404(Case, id=case_id)
        file = request.FILES.get('file')

        if not file:
            return Response({"error": "File is required"}, status=status.HTTP_400_BAD_REQUEST)

        document = Document.objects.create(case=case, document_type=document_type, file=file)
        return Response(DocumentSerializer(document).data, status=status.HTTP_201_CREATED)

# Get the latest document for each type
class LatestDocumentView(APIView):
    def get(self, request, case_id, document_type):
        case = get_object_or_404(Case, id=case_id)
        document = Document.objects.filter(case=case, document_type=document_type, is_latest=True).first()

        if not document:
            return Response({"error": "No document found."}, status=status.HTTP_404_NOT_FOUND)

        return Response(DocumentSerializer(document).data)

# Set a document as the selected one
class SelectDocumentView(APIView):
    def post(self, request, document_id):
        document = get_object_or_404(Document, id=document_id)

        # Unselect any previously selected document of the same type for the case
        Document.objects.filter(case=document.case, document_type=document.document_type).update(is_selected=False)

        document.is_selected = True
        document.save()

        return Response({"message": "Document selected successfully."}, status=status.HTTP_200_OK)


class CaseDocumentsView(APIView):
    def get(self, request, case_id):
        case = get_object_or_404(Case, id=case_id)
        documents = Document.objects.filter(case=case)
        serializer = DocumentSerializer(documents, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)
    

from rest_framework.decorators import action
from rest_framework.response import Response

class QCEntryAPIView(APIView):
    permission_classes = [IsAccountManager | IsFactoryOwner | IsBrandOwner]  # Default permission for all views

    # GET method to list completed QC entries
    def get(self, request, *args, **kwargs):
        case_id = request.query_params.get('case_id')  # Fetch case_id from query parameters
        if not case_id:
            return Response({"error": "case_id is required"}, status=status.HTTP_400_BAD_REQUEST)
        
        if self.request.path.endswith('completed/') and hasattr(request.user, 'brandowner'):
            # Get all completed QC entries
            case = get_object_or_404(Case, id = case_id)
            completed_qc_entries = QCEntry.objects.filter( case=case, verified_by_am=True)
            serializer = QCEntrySerializer(completed_qc_entries, many=True)
            return Response(serializer.data)
        if self.request.path.endswith('completed/') and not hasattr(request.user, 'brandowner'):
            case = get_object_or_404(Case, id = case_id)
            completed_qc_entries = QCEntry.objects.filter( case=case)
            serializer = QCEntrySerializer(completed_qc_entries, many=True)
            return Response(serializer.data)
        else:
            return Response({"error": "Invalid URL"}, status=status.HTTP_400_BAD_REQUEST)

    # POST method to create a new QC entry (for Account Managers)
    def post(self, request, *args, **kwargs):
        serializer = QCEntrySerializer(data=request.data)
        if serializer.is_valid():
            serializer.save()
            return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    # PATCH method for Factory Owner to update QC with document and status
    def patch(self, request, pk=None, *args, **kwargs):
        try:
            qc_entry = QCEntry.objects.get(pk=pk)
        except QCEntry.DoesNotExist:
            return Response({"error": "QC Entry not found"}, status=status.HTTP_404_NOT_FOUND)
        
        # Update the "is_done" field if provided
        is_done = request.data.get('is_done', qc_entry.is_done)
        if isinstance(is_done, str):
            if is_done.lower() == 'true':
                is_done = True
            elif is_done.lower() == 'false':
                is_done = False
            else:
                return Response({"error": "Invalid value for is_done"}, status=status.HTTP_400_BAD_REQUEST)
        qc_entry.is_done = is_done

        # Update document if provided
        if 'document' in request.FILES:
            qc_entry.document = request.FILES['document']

        # Update verification status if provided
        if 'verified_by_am' in request.data:
            verified_by_am = request.data.get('verified_by_am')
            if isinstance(verified_by_am, str):
                if verified_by_am.lower() == 'true':
                    qc_entry.verified_by_am = True
                elif verified_by_am.lower() == 'false':
                    qc_entry.verified_by_am = False
                else:
                    return Response({"error": "Invalid value for verified_by_am"}, status=status.HTTP_400_BAD_REQUEST)
            else:
                qc_entry.verified_by_am = verified_by_am

        qc_entry.save()
        return Response(QCEntrySerializer(qc_entry).data)
    
    
class DispatchAPIView(APIView):
    permission_classes = [IsFactoryOwner | IsBrandOwner | IsAccountManager]

    # GET method to retrieve dispatch details for a specific case
    def get(self, request, case_id=None, *args, **kwargs):
        case = get_object_or_404(Case, id=case_id)
        dispatch = get_object_or_404(Dispatch, case=case)
        serializer = DispatchSerializer(dispatch)
        return Response(serializer.data, status=status.HTTP_200_OK)

    # PATCH method to allow factory owner to update dispatch details
    def patch(self, request, case_id=None, *args, **kwargs):
        case = get_object_or_404(Case, id=case_id)

        user = request.user
        is_factory_owner = hasattr(user, 'factoryowner')
        is_brand_owner = hasattr(user, 'brandowner')

        # Factory Owner: full dispatch update (existing behavior)
        if is_factory_owner:
            # Check if dispatch exists, if not, create it with default status 'in_production'
            dispatch, created = Dispatch.objects.get_or_create(
                case=case,
                defaults={
                    'manufacturing_status': 'in_production',
                    'updated_by': user,
                }
            )

            # If address is provided in the request, validate it
            address_id = request.data.get('address')
            if address_id:
                address = get_object_or_404(Address, id=address_id)
                dispatch.address = address

            # Update the dispatch entry with the remaining data
            serializer = DispatchSerializer(dispatch, data=request.data, partial=True)
            if serializer.is_valid():
                serializer.save(updated_by=request.user)
                return Response(serializer.data, status=status.HTTP_200_OK)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        # Brand Owner: allow updating address, or tracking_number for self_delivery
        if is_brand_owner:
            dispatch = Dispatch.objects.filter(case=case).first()
            
            # For self_delivery, Brand Owner can update tracking_number
            if dispatch and dispatch.delivery_type == 'self_delivery' and 'tracking_number' in request.data:
                allowed_fields = {'tracking_number'}
                incoming_keys = set(request.data.keys())
                extra_keys = incoming_keys - allowed_fields
                if extra_keys:
                    return Response({'detail': 'Brand Owner can only update tracking_number for self delivery.'}, status=status.HTTP_403_FORBIDDEN)
                
                tracking_number = request.data.get('tracking_number')
                dispatch.tracking_number = tracking_number
                dispatch.save(update_fields=['tracking_number'])
                return Response(DispatchSerializer(dispatch).data, status=status.HTTP_200_OK)
            
            # Otherwise, only 'address' is permitted from Brand Owner through this endpoint
            allowed_fields = {'address'}
            incoming_keys = set(request.data.keys())
            extra_keys = incoming_keys - allowed_fields
            if not incoming_keys or 'address' not in incoming_keys:
                return Response({'detail': 'Address id is required.'}, status=status.HTTP_400_BAD_REQUEST)
            if extra_keys:
                return Response({'detail': 'Brand Owner can only update address via this endpoint.'}, status=status.HTTP_403_FORBIDDEN)

            # Ensure address belongs to the same Brand Owner
            address_id = request.data.get('address')
            address = get_object_or_404(Address, id=address_id)
            brand_owner = getattr(user, 'brandowner', None)
            if getattr(address, 'brand_owner_id', None) != getattr(brand_owner, 'id', None):
                return Response({'detail': 'You can only set your own address.'}, status=status.HTTP_403_FORBIDDEN)

            dispatch, created = Dispatch.objects.get_or_create(
                case=case,
                defaults={
                    'manufacturing_status': 'in_production',
                    'updated_by': user,
                }
            )
            dispatch.address = address
            # Save only the relevant fields
            try:
                dispatch.save(update_fields=['address'])
            except Exception:
                dispatch.save()
            return Response(DispatchSerializer(dispatch).data, status=status.HTTP_200_OK)

        # Other roles are not allowed to patch here
        return Response({"error": "You do not have permission to update dispatch details."}, status=status.HTTP_403_FORBIDDEN)

    # POST method to create dispatch details (with default status 'in_production' and no address)
    def post(self, request,case_id=None,  *args, **kwargs):
        

        # Ensure the provided case exists
        case = get_object_or_404(Case, id=case_id)
        address = get_object_or_404(Address, id=request.data['address'])
        # Ensure that dispatch doesn't already exist for the case
        if Dispatch.objects.filter(case=case).exists():
            return Response({"error": "Dispatch already exists for this case."}, status=status.HTTP_400_BAD_REQUEST)

        # Create the dispatch without address and set default status to 'in_production'
        serializer = DispatchSerializer(data=request.data, partial=True)
        if serializer.is_valid():
            serializer.save(case=case, address=address, manufacturing_status='in_production', updated_by=request.user)
            return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class DispatchSetDeliveryTypeAPIView(APIView):
    """Brand Owner selects delivery type first, then provides address."""
    permission_classes = [IsBrandOwner]

    def patch(self, request, case_id):
        case = get_object_or_404(Case, id=case_id)
        dispatch = Dispatch.objects.filter(case=case).first()

        # If dispatch does not exist yet we require delivery_type in this request
        if not dispatch:
            incoming_type = request.data.get('delivery_type')
            if not incoming_type:
                return Response({'delivery_type': 'This field is required.'}, status=status.HTTP_400_BAD_REQUEST)
            # Create with provided delivery_type so we do not hit NOT NULL legacy constraint
            dispatch = Dispatch(
                case=case,
                manufacturing_status='in_production',
                updated_by=request.user,
                delivery_type=incoming_type
            )
            # Address optional; if provided attempt to attach
            address_id = request.data.get('address')
            if address_id:
                try:
                    dispatch.address = Address.objects.get(id=address_id)
                except Address.DoesNotExist:
                    return Response({'address': 'Invalid id.'}, status=status.HTTP_400_BAD_REQUEST)
            dispatch.save()
            return Response(DispatchSerializer(dispatch).data, status=status.HTTP_200_OK)

        # Existing dispatch: pass through serializer for immutability rules
        serializer = DispatchDeliveryTypeSerializer(dispatch, data=request.data, partial=True)
        if serializer.is_valid():
            serializer.save()
            return Response(DispatchSerializer(dispatch).data, status=status.HTTP_200_OK)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class DispatchPackingUpdateAPIView(APIView):
    """Factory Owner updates packing details (for faoud_delivers and self_delivery)."""
    permission_classes = [IsFactoryOwner]

    def patch(self, request, case_id):
        case = get_object_or_404(Case, id=case_id)
        dispatch = get_object_or_404(Dispatch, case=case)
        serializer = DispatchPackingSerializer(dispatch, data=request.data, partial=True)
        if serializer.is_valid():
            serializer.save()
            return Response(DispatchSerializer(dispatch).data)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class DispatchDetailsUpdateAPIView(APIView):
    """Account Manager updates dispatch details after packing details present."""
    permission_classes = [IsAccountManager]

    def patch(self, request, case_id):
        case = get_object_or_404(Case, id=case_id)
        dispatch = get_object_or_404(Dispatch, case=case)
        serializer = DispatchDetailsSerializer(dispatch, data=request.data, partial=True)
        if serializer.is_valid():
            serializer.save(updated_by=request.user)
            return Response(DispatchSerializer(dispatch).data)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class DispatchPickupAPIView(APIView):
    """Factory Owner marks pickup after tracking number set."""
    permission_classes = [IsFactoryOwner]

    def patch(self, request, case_id):
        case = get_object_or_404(Case, id=case_id)
        dispatch = get_object_or_404(Dispatch, case=case)
        serializer = DispatchPickupSerializer(dispatch, data={'picked_up': True}, partial=True)
        if serializer.is_valid():
            serializer.save(picked_up_marked_by=getattr(request.user, 'factoryowner', None))
            return Response(DispatchSerializer(dispatch).data)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class PickupSlotListCreateAPIView(APIView):
    """List or create pickup slots for a dispatch (by case_id)."""
    permission_classes = [IsAccountManager | IsFactoryOwner | IsBrandOwner]

    def get(self, request, case_id):
        case = get_object_or_404(Case, id=case_id)
        # Previously this returned 404 if a Dispatch didn't exist yet for the case,
        # which caused the frontend to fail while simply opening the page.
        # Create (or fetch) a lightweight Dispatch record on first access so
        # the UI can show an empty list of slots instead of erroring out.
        dispatch, _ = Dispatch.objects.get_or_create(
            case=case,
            defaults={
                'manufacturing_status': 'in_production',
                'updated_by': request.user,
            }
        )
        slots = PickupSlot.objects.filter(dispatch=dispatch, is_active=True).order_by('start_time')
        return Response(PickupSlotSerializer(slots, many=True).data)

    def post(self, request, case_id):
        # Only Factory Owner can create slots
        if not hasattr(request.user, 'factoryowner'):
            return Response({'detail': 'Only Factory Owners can create pickup slots.'}, status=status.HTTP_403_FORBIDDEN)
        case = get_object_or_404(Case, id=case_id)
        dispatch = get_object_or_404(Dispatch, case=case)
        # Enforce that packing details must be provided before offering slots
        if not (dispatch.packing_details and dispatch.packing_details.strip()):
            return Response({'detail': 'Packing details must be saved before creating pickup slots.'}, status=status.HTTP_400_BAD_REQUEST)
        # Prevent new slots if a selection has been made
        if getattr(dispatch, 'selected_pickup_slot_id', None):
            return Response({'detail': 'Pickup slot already selected. New slots cannot be created.'}, status=status.HTTP_400_BAD_REQUEST)
        serializer = PickupSlotSerializer(data=request.data)
        if serializer.is_valid():
            start_time = serializer.validated_data['start_time']
            end_time = serializer.validated_data['end_time']
            # Basic temporal validations
            if end_time <= start_time:
                return Response({'detail': 'End time must be after start time.'}, status=status.HTTP_400_BAD_REQUEST)
            now = timezone.now()
            if start_time <= now:
                return Response({'detail': 'Start time must be in the future.'}, status=status.HTTP_400_BAD_REQUEST)
            # Allow overlapping proposed slots until selection is made.
            slot = PickupSlot.objects.create(
                dispatch=dispatch,
                start_time=serializer.validated_data['start_time'],
                end_time=serializer.validated_data['end_time'],
                notes=serializer.validated_data.get('notes'),
                created_by=getattr(request.user, 'factoryowner', None),
                is_active=True,
            )
            return Response(PickupSlotSerializer(slot).data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class PickupSlotUpdateAPIView(APIView):
    """Update or deactivate a pickup slot (Factory Owner only)."""
    permission_classes = [IsFactoryOwner]

    def patch(self, request, case_id, slot_id):
        case = get_object_or_404(Case, id=case_id)
        dispatch = get_object_or_404(Dispatch, case=case)
        slot = get_object_or_404(PickupSlot, id=slot_id, dispatch=dispatch)
        # Disallow editing the selected slot
        if getattr(dispatch, 'selected_pickup_slot_id', None) == slot.id:
            return Response({'detail': 'Selected pickup slot cannot be modified or deactivated.'}, status=status.HTTP_400_BAD_REQUEST)
        serializer = PickupSlotSerializer(slot, data=request.data, partial=True)
        if serializer.is_valid():
            # Prevent re-activating other slots if a selection is already made
            if getattr(dispatch, 'selected_pickup_slot_id', None) and serializer.validated_data.get('is_active'):
                return Response({'detail': 'Cannot activate another slot. Pickup slot already selected.'}, status=status.HTTP_400_BAD_REQUEST)
            for attr, value in serializer.validated_data.items():
                setattr(slot, attr, value)
            slot.save()
            return Response(PickupSlotSerializer(slot).data)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class PickupSlotSelectAPIView(APIView):
    """Role-based slot selection: AM for 'faoud_delivers', Brand Owner for 'self_delivery'."""
    permission_classes = [IsAccountManager | IsBrandOwner]

    def post(self, request, case_id):
        slot_id = request.data.get('slot_id')
        if not slot_id:
            return Response({'slot_id': 'This field is required.'}, status=status.HTTP_400_BAD_REQUEST)

        case = get_object_or_404(Case, id=case_id)
        dispatch = get_object_or_404(Dispatch, case=case)

        # Prevent changing selection once set
        if getattr(dispatch, 'selected_pickup_slot_id', None):
            return Response({'detail': 'Pickup slot already selected and cannot be changed.'}, status=status.HTTP_400_BAD_REQUEST)

        # Enforce role based on delivery_type
        delivery_type = getattr(dispatch, 'delivery_type', None)
        if not delivery_type:
            return Response({'detail': 'Delivery type must be set before selecting a pickup slot.'}, status=status.HTTP_400_BAD_REQUEST)

        # Normalize and determine allowed role
        dt = str(delivery_type).lower()
        if dt == 'faoud_delivers':
            allowed_role = 'account_manager'
        elif dt in ('self_delivery', 'self_delivers'):
            allowed_role = 'brand_owner'
        else:
            return Response({'detail': f"Unsupported delivery_type '{delivery_type}'."}, status=status.HTTP_400_BAD_REQUEST)

        # Determine caller role
        if hasattr(request.user, 'am'):
            caller_role = 'account_manager'
        elif hasattr(request.user, 'brandowner'):
            caller_role = 'brand_owner'
        else:
            return Response({'detail': 'Only Account Managers or Brand Owners can select pickup slots.'}, status=status.HTTP_403_FORBIDDEN)

        if caller_role != allowed_role:
            human_dt = delivery_type.replace('_', ' ')
            required = 'Account Manager' if allowed_role == 'account_manager' else 'Brand Owner'
            return Response({'detail': f"For '{human_dt}', only a {required} can select a pickup slot."}, status=status.HTTP_403_FORBIDDEN)

        slot = get_object_or_404(PickupSlot, id=slot_id, dispatch=dispatch, is_active=True)

        # Set planned delivery datetime to slot start_time, record selected slot, and initiate delivery
        dispatch.delivery_datetime = slot.start_time
        dispatch.delivery_initiated = True
        # selected_pickup_slot is optional in DB; set if column exists
        try:
            setattr(dispatch, 'selected_pickup_slot', slot)
            dispatch.save(update_fields=['delivery_datetime', 'delivery_initiated', 'selected_pickup_slot'])
        except Exception:
            # If the column doesn't exist (legacy DB), save without it
            dispatch.save(update_fields=['delivery_datetime', 'delivery_initiated'])
        # Deactivate all other slots; ensure selected remains active
        PickupSlot.objects.filter(dispatch=dispatch).exclude(id=slot.id).update(is_active=False)
        if not slot.is_active:
            slot.is_active = True
            slot.save(update_fields=['is_active'])
        return Response(DispatchSerializer(dispatch).data, status=status.HTTP_200_OK)




from django.shortcuts import render, get_object_or_404
from django.http import JsonResponse
from .models import Address, Brand

from rest_framework import generics
from .serializers import AddressSerializer
from rest_framework.permissions import IsAuthenticated

class AddAddressView(generics.CreateAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = AddressSerializer

    def post(self, request, *args, **kwargs):
        brand_owner = get_object_or_404(BrandOwner, user=request.user)
        form = AddressForm(request.data)
        if form.is_valid():
            address = form.save(commit=False)
            address.brand_owner = brand_owner
            address.save()
            serializer = self.get_serializer(address)
            return Response(serializer.data, status=status.HTTP_201_CREATED)
        return JsonResponse({"errors": form.errors}, status=400)

class AddressListView(generics.ListAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = AddressSerializer

    def get_queryset(self):
        brand_owner = get_object_or_404(BrandOwner, user=self.request.user)
        return Address.objects.filter(brand_owner=brand_owner)
    


from rest_framework.parsers import MultiPartParser
class DocumentUpdateAPIView(APIView):
    """
    API to update or create a document (PI or PO)
    """

    def post(self, request, case_id, document_type):
        case = get_object_or_404(Case, id=case_id)


        # Generate the PDF
        pdf_path = generate_pdf(case, document_type)

        # Save or update the document
        document, created = Document.objects.update_or_create(
            case=case,
            document_type=document_type,
            defaults={'file': pdf_path}
        )

        if created:
            message = "Document created successfully."
        else:
            message = "Document updated successfully."

        return Response({'message': message, 'document_id': document.id}, status=status.HTTP_200_OK)

class FetchDocumentsByBidAPIView(APIView):
    permission_classes = [IsAccountManager | IsBrandOwner | IsFactoryOwner]

    def get_role(self, user):
        """
        Determine the role of the authenticated user.
        """
        if hasattr(user, 'brandowner'):
            return 'brand_owner'
        elif hasattr(user, 'am'):
            return 'account_manager'
        elif hasattr(user, 'formulator'):
            return 'Formulator'
        elif hasattr(user, 'factoryowner'):
            return 'factory_owner'
        return 'Unknown'

    def get(self, request, bid_id):
        # Determine the user's role
        user = request.user
        role = self.get_role(user)

        # Define document access based on user roles
        role_document_access = {
            "account_manager": ["TOKEN_PI", "ADVANCE_PI", "FINAL_PI", "TOKEN_PO", "ADVANCE_PO", "FINAL_PO", 'FACTORY_PI', 'FACTORY_PO'],
            "brand_owner": ["TOKEN_PI", "ADVANCE_PI", "FINAL_PI", "TOKEN_PO", "ADVANCE_PO", "FINAL_PO", 'SAMPLE_PO'],
            "factory_owner": ["FACTORY_PI", "FACTORY_PO", "SAMPLE_PO"]
        }

        # Get allowed document types for the user's role
        allowed_document_types = role_document_access.get(role, [])

        if not allowed_document_types:
            return Response(
                {"error": "You do not have permission to view these documents."},
                status=status.HTTP_403_FORBIDDEN
            )

        # Filter documents based on bid_id and allowed document types
        documents = Document.objects.filter(
            bid_id=bid_id,
            document_type__in=allowed_document_types
        )

        # Serialize and return the filtered documents
        serializer = DocumentSerializer(documents, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)
class FetchAllDocumentsAPIView(APIView):
    permission_classes = [ IsAccountManager | IsBrandOwner | IsFactoryOwner]

    def get_role(self, user):
        """
        Determine the role of the authenticated user.
        """
        if hasattr(user, 'brandowner'):
            return 'brand_owner'
        elif hasattr(user, 'am'):
            return 'account_manager'
        elif hasattr(user, 'formulator'):
            return 'Formulator'
        elif hasattr(user, 'factoryowner'):
            return 'factory_owner'
        return 'Unknown'

    def get(self, request, case_id):
        # Fetch the case or return a 404 if not found
        case = get_object_or_404(Case, id=case_id)

        # Determine the user's role
        user = request.user
        role = self.get_role(user)

        # Define document access based on user roles
        role_document_access = {
            "account_manager": ["TOKEN_PI", "ADVANCE_PI", "FINAL_PI","TOKEN_PO", "ADVANCE_PO", "FINAL_PO",'FACTORY_PI', 'FACTORY_PO',],
            "brand_owner": ["TOKEN_PI", "ADVANCE_PI", "FINAL_PI","TOKEN_PO", "ADVANCE_PO", "FINAL_PO",'SAMPLE_PO'],
            "factory_owner": ["FACTORY_PI", "FACTORY_PO", "SAMPLE_PO"]
        }

        # Get allowed document types for the user's role
        allowed_document_types = role_document_access.get(role, [])

        if not allowed_document_types:
            return Response(
                {"error": "You do not have permission to view these documents."},
                status=status.HTTP_403_FORBIDDEN
            )

        # Filter documents based on the allowed types
        documents = case.documents.filter(document_type__in=allowed_document_types)

        # Serialize and return the filtered documents
        serializer = DocumentSerializer(documents, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)


class UploadDocumentAPIView(APIView):
    """
    API to upload a document directly for a specific case and document type.
    """
    parser_classes = [MultiPartParser]

    def post(self, request, case_id, document_type):
        # Validate the case
        case = get_object_or_404(Case, id=case_id)

        # Validate the document type
        valid_document_types = [choice[0] for choice in Document.DOCUMENT_TYPE]
        if document_type not in valid_document_types:
            return Response(
                {"error": f"Invalid document type. Valid types are: {', '.join(valid_document_types)}"},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Validate file presence
        uploaded_file = request.FILES.get('file')
        if not uploaded_file:
            return Response({"error": "No file provided."}, status=status.HTTP_400_BAD_REQUEST)

        # Get the associated order (use the first order for simplicity, can be modified)


        # Save the uploaded document
        document, created = Document.objects.update_or_create(
            case=case,
            document_type=document_type,
            defaults={'file': uploaded_file}
        )

        if created:
            message = "Document uploaded successfully."
        else:
            message = "Document updated successfully."

        return Response({'message': message, 'document_id': document.id}, status=status.HTTP_200_OK)
    



class BrandCompletion(APIView):
    permission_classes = [IsBrandOwner]
    def get(self, request, brand_id):
        brand = get_object_or_404(Brand, pk=brand_id)
        return Response({'completion': BrandSerializer(brand).data['completion']})

class FieldUpload(APIView):
    parser_classes = [MultiPartParser]
    permission_classes = [IsBrandOwner]
    def post(self, request, brand_id, field):
        if field not in ['logo','tm_certificate','gst_certificate',
                         'registration_certificate']:
            return Response({"error": "Invalid field"}, status=400)
        brand = get_object_or_404(Brand, pk=brand_id)
        file  = request.FILES.get('file')
        if not file:
            return Response({"error": "File missing"}, status=400)
        setattr(brand, field, file)
        brand._changed_by = request.user     # for versioning signal
        brand.save()
        return Response(BrandSerializer(brand).data)
