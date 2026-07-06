from datetime import datetime, timedelta
from django.utils import timezone
from django.shortcuts import render
from django.contrib.admin.views.decorators import staff_member_required
from django.db.models import Count, Sum, Prefetch
from collections import defaultdict

from user.models import BrandOwner, FactoryOwner
from utils.models import Brand
from case.models import Case, Stage, ProgressStage
from supply.models import Bid
from payments.models import Order, PaymentLayer, SampleOrder
from product.models import Category, Subcategory
from supply.models import Factory

@staff_member_required
def admin_dashboard_view(request):
    """
    Custom Admin Dashboard view with enhanced KPI insight boxes and chart data.
    Includes extra analysis for selected BrandOwner or Case and additional graphs.
    """
    now = timezone.now()
    default_start = now - timedelta(days=4)
    default_end = now

    start_date_str = request.GET.get('start_date')
    end_date_str = request.GET.get('end_date')
    brandowner_id = request.GET.get('brandowner_id')
    case_id = request.GET.get('case_id')

    did_search = (brandowner_id or case_id)

    try:
        if start_date_str:
            start_date = datetime.strptime(start_date_str, '%Y-%m-%d')
        else:
            start_date = default_start
        if end_date_str:
            # Include end date fully by adding one day
            end_date = datetime.strptime(end_date_str, '%Y-%m-%d') + timedelta(days=1)
        else:
            end_date = default_end
    except ValueError:
        start_date = default_start
        end_date = default_end

    # Query data in the date range
    brandowners_qs = BrandOwner.objects.filter(user__date_joined__range=(start_date, end_date))
    brands_qs = Brand.objects.filter(created_at__range=(start_date, end_date))
    factories_qs = FactoryOwner.objects.filter(user__date_joined__range=(start_date, end_date))
    cases_qs = Case.objects.filter(created_at__range=(start_date, end_date))
    bids_qs = Bid.objects.filter(created_at__range=(start_date, end_date))
    sample_orders_qs = Bid.objects.filter(created_at__range=(start_date, end_date), status='SAMPLE_ORDERED')
    orders_qs = Order.objects.filter(created_at__range=(start_date, end_date))
    payment_layers_qs = PaymentLayer.objects.filter(created_at__range=(start_date, end_date), status='PAID')

    # NOTE: Updated factory_selected_qs – assuming case.factory_selected is a BooleanField.
    # factory_selected_qs = cases_qs.filter(factory_selected != None)
    factory_selected_qs = cases_qs.filter(factory__isnull=False)
    dispatched_stage = Stage.objects.get(name="Tracking")
    # NOTE: Using a hypothetical method or property on Case to check if dispatched.
    case_dispatched_qs = cases_qs.filter(stages__in=[dispatched_stage])

    # Global KPIs
    brandowners_added = brandowners_qs.count()
    brands_added = brands_qs.count()
    factories_added = factories_qs.count()
    cases_added = cases_qs.count()
    bids_added = bids_qs.count()
    sample_orders_count = sample_orders_qs.count()
    orders_count = orders_qs.count()
    total_paid = payment_layers_qs.aggregate(s=Sum('amount'))['s'] or 0
    factory_selected = factory_selected_qs.count()
    units_requirement_raised = cases_qs.aggregate(s=Sum('quantity'))['s'] or 0
    # NOTE: Assuming Order model also has a 'quatity' field.
    units_ordered = cases_qs.aggregate(s=Sum('quantity'))['s'] or 0
    case_dispatched = case_dispatched_qs.count()

    # Build daily aggregates for Quantity vs Time graph
    dates_list = []
    daily_units_requirement = []
    daily_units_ordered = []
    current_date = start_date
    while current_date < end_date:
        next_date = current_date + timedelta(days=1)
        dates_list.append(current_date.strftime("%Y-%m-%d"))
        daily_req = cases_qs.filter(created_at__range=(current_date, next_date)).aggregate(s=Sum('quantity'))['s'] or 0
        daily_ord = cases_qs.filter(created_at__range=(current_date, next_date)).aggregate(s=Sum('quantity'))['s'] or 0
        daily_units_requirement.append(daily_req)
        daily_units_ordered.append(daily_ord)
        current_date = next_date

    # New: Build bid count for every case (sorted by creation day)
    cases_bids_data = []
    for case_item in cases_qs.order_by('created_at'):
        bid_count = bids_qs.filter(case=case_item).count()
        cases_bids_data.append({'id': case_item.id, 'bid_count': bid_count})

    # Additional bid metrics for the graph
    bids_in_review = bids_qs.filter(status="in_review").count()
    bid_sample_ordered = bids_qs.filter(status="SAMPLE_ORDERED").count()
    bid_accepted = bids_qs.filter(status="accepted").count()

    # For FactoryOwners - NOTE: These are placeholders. Adjust the filters based on your data model.
    # Orders available for them could be orders not yet assigned to a factory (assumed field: factory_assigned)
    factory_orders_available = 0
    # Orders they bid for (distinct orders from Bid objects with a related factory owner)
    orders_they_bid_for = 0
    bids_raised = bids_qs.count()
    bids_accepted = bids_qs.filter(status="accepted").count()
    bids_rejected = bids_qs.filter(status="rejected").count()

    # BrandOwner / Case details and additional analysis
    selected_brandowner = None
    selected_case = None
    brandowner_cases = []
    products_in_case = []
    sample_orders_for_case = []
    orders_for_case = []
    total_paid_for_case = 0
    brandowner_orders_count = 0
    brandowner_total_paid = 0

    if brandowner_id:
        try:
            selected_brandowner = BrandOwner.objects.get(pk=brandowner_id)
            # NOTE: This query assumes multiple cases; adjust if needed.
            brandowner_cases = Case.objects.filter(brand_owner=selected_brandowner)
            brandowner_orders_count = Order.objects.filter(case__in=brandowner_cases).count()
            brandowner_total_paid = PaymentLayer.objects.filter(order__case__in=brandowner_cases, status='PAID').aggregate(s=Sum('amount'))['s'] or 0
        except BrandOwner.DoesNotExist:
            selected_brandowner = None

    if case_id:
        try:
            selected_case = Case.objects.get(pk=case_id)
            if selected_case.product:
                products_in_case = [selected_case.product]
            sample_orders_for_case = selected_case.sample_orders.all()
            orders_for_case = selected_case.orders.all()
            payment_for_case = PaymentLayer.objects.filter(order__case=selected_case, status='PAID')
            total_paid_for_case = payment_for_case.aggregate(s=Sum('amount'))['s'] or 0
        except Case.DoesNotExist:
            selected_case = None

    # Chart data for stages (existing)
    all_stages = Stage.objects.all()
    stage_case_counts = []
    for st in all_stages:
        ccount = ProgressStage.objects.filter(stage=st).values('case').distinct().count()
        stage_case_counts.append({'stage_name': st.name, 'count': ccount})

    bids_by_status = (
        bids_qs.values('status')
        .annotate(status_count=Count('id'))
        .order_by()
    )
    cases_by_category = (
        cases_qs.values('category')
        .annotate(category_count=Count('id'))
        .order_by()
    )

    # --- Data for subcategory/category vs factories visualizations ---
    # Category: use 'factoriesCategory'
    # Subcategory: use 'factories'

    all_categories = Category.objects.prefetch_related(
        Prefetch(
            'subcategories',
            queryset=Subcategory.objects.annotate(
                factories_count=Count('factories')
            ).prefetch_related('factories')
        )
    ).annotate(factories_count=Count('factoriesCategory')).all()

    subcategories = Subcategory.objects.prefetch_related('factories').all()
    subcategory_names = [sub.name for sub in subcategories]
    subcategory_factories_count = [sub.factories.count() for sub in subcategories]
    category_names = [cat.name for cat in all_categories]
    category_factories_count = [cat.factoriesCategory.count() for cat in all_categories]

    context = {
        'start_date': start_date_str or default_start.strftime('%Y-%m-%d'),
        'end_date': end_date_str or default_end.strftime('%Y-%m-%d'),
        'brandowners_added': brandowners_added,
        'brands_added': brands_added,
        'factories_added': factories_added,
        'cases_added': cases_added,
        'bids_added': bids_added,
        'sample_orders_count': sample_orders_count,
        'orders_count': orders_count,
        'total_paid': total_paid,
        'units_requirement_raised': units_requirement_raised,
        'units_ordered': units_ordered,
        'factory_selected': factory_selected,
        'case_dispatched': case_dispatched,

        # Daily data for "Quantity vs Time"
        'dates_list': dates_list,
        'daily_units_requirement': daily_units_requirement,
        'daily_units_ordered': daily_units_ordered,

        # Additional graphs data
        'bids_in_review': bids_in_review,
        'bid_sample_ordered': bid_sample_ordered,
        'bid_accepted': bid_accepted,
        'factory_orders_available': factory_orders_available,
        'orders_they_bid_for': orders_they_bid_for,
        'bids_raised': bids_raised,
        'bids_accepted': bids_accepted,
        'bids_rejected': bids_rejected,

        'all_brandowners': BrandOwner.objects.all(),
        'all_cases': Case.objects.all(),
        'selected_brandowner': selected_brandowner,
        'selected_case': selected_case,
        'brandowner_cases': brandowner_cases,
        'products_in_case': products_in_case,
        'sample_orders_for_case': sample_orders_for_case,
        'orders_for_case': orders_for_case,
        'total_paid_for_case': total_paid_for_case,
        'brandowner_orders_count': brandowner_orders_count,
        'brandowner_total_paid': brandowner_total_paid,

        'stage_case_counts': stage_case_counts,
        'bids_by_status': bids_by_status,
        'cases_by_category': cases_by_category,

        'did_search': did_search,
        'cases_bids_data': cases_bids_data,  # new graph dataset
        # --- New context for subcategory/category vs factories visualizations ---
        'all_categories': all_categories,
        'subcategory_names': subcategory_names,
        'subcategory_factories_count': subcategory_factories_count,
        'category_names': category_names,
        'category_factories_count': category_factories_count,
    }
    return render(request, "admin/custom_dashboard.html", context)
