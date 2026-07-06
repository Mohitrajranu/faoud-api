from django.db import models
from django.db import IntegrityError, connection, transaction
from django.forms import ValidationError
from django.db.models import JSONField

from django.contrib.auth.models import User
from django.core.validators import RegexValidator

from case.models import Case


def validate_website(value):
    # You can customize this regex for specific domain validation (like .com, .in)
    if value and not value.endswith(('.com', '.in', '.org', '.net')):
        raise ValidationError('Invalid website URL. It should end with .com, .in, .org, etc.')

class Brand(models.Model):
    id_name = models.CharField(max_length=100, default='Brand')
    name = models.CharField(max_length=100)
    country = models.CharField(
        max_length=100,
        blank=True,
        null=True,
        default='India',  # Set a default country if needed
        help_text="Country where the brand is based"
    )
    website = models.CharField(max_length=255, blank=True, null=True)
    director_name = models.CharField(max_length=255, blank=True, null=True)
    director_number = models.CharField(max_length=15, blank=True, null=True)
    director_email = models.EmailField(blank=True, null=True)
    office_address = models.TextField(blank=True, null=True)
    poc_name = models.CharField(max_length=255, blank=True, null=True)
    poc_number = models.CharField(max_length=15, blank=True, null=True)
    poc_email = models.EmailField(blank=True, null=True)
    gst_number = models.CharField(max_length=15, blank=True, null=True)
    tm_certificate = models.FileField(upload_to='brand_certificates/tm/', blank=True, null=True)
    gst_certificate = models.FileField(upload_to='brand_certificates/gst/', blank=True, null=True)
    locked = models.BooleanField(default=False) 
    IMMUTABLE_FIELDS = ('name', 'gst_number', 'legal_entity')
    # models.py
    logo = models.ImageField(upload_to='brand_logos/', blank=True, null=True)

    registration_certificate = models.FileField(
        upload_to='brand_certificates/registration/', blank=True, null=True
    )
    legal_entity = models.CharField(max_length=255, blank=True, null=True)
    notes = models.TextField(blank=True, default="")

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.name
    
class BrandVersion(models.Model):
    brand       = models.ForeignKey(Brand, related_name='versions',
                                                              on_delete=models.CASCADE)
    snapshot    = JSONField()         
    changed_by  = models.ForeignKey(User, on_delete=models.SET_NULL,
                                    null=True, blank=True)
    created_at  = models.DateTimeField(auto_now_add=True)
    


from django.db import models

class Address(models.Model):
    street = models.CharField(max_length=255, default='A 501 Mont Vert Corsica')
    city = models.CharField(max_length=100, default='Pune')
    state = models.CharField(max_length=100, blank=True, null=True, default='MH')
    zip_code = models.CharField(max_length=20, blank=True, null=True, default='478902')
    country = models.CharField(max_length=100, default='India')
    phone_number = models.CharField(max_length=15, blank=True, null=True)
    alternate_phone = models.CharField(max_length=15, blank=True, null=True)
    email = models.EmailField(blank=True, null=True)
    landmark = models.CharField(max_length=255, blank=True, null=True)
    brand = models.ForeignKey("utils.Brand", related_name="addresses_brand", on_delete=models.CASCADE, blank=True, null=True)
    brand_owner = models.ForeignKey("user.BrandOwner", related_name="addresses", on_delete=models.CASCADE, blank=True, null=True)

    def __str__(self):
        return f"{self.street}, {self.city}, {self.country}"
    

class Brief(models.Model):
    id_name = models.CharField(max_length=100, default='Brief')
    brief = models.TextField(blank=True, null=True)
    added_by = models.CharField(max_length=100, blank=True, null=True)
    date = models.DateField(auto_now_add=True)
    formulation = models.ForeignKey('formulation.Formulation', on_delete=models.CASCADE, blank=True, null=True) 
    case = models.ForeignKey('case.Case', on_delete=models.CASCADE, blank=True, null=True)  
    product = models.ForeignKey('product.Product', on_delete=models.CASCADE, blank=True, null=True) 

    def __str__(self):
        return self.id_name
    

class Document(models.Model):
    DOCUMENT_TYPE = (
        ('TOKEN_PI', 'Token PI'),
        ('TOKEN_PO', 'Token PO'),
        ('ADVANCE_PI', 'Advance PI'),
        ('ADVANCE_PO', 'Advance PO'),
        ('FINAL_PI', 'Final PI'),
        ('FINAL_PO', 'Final PO'),
        ('FACTORY_PI', 'Factory PI'),
        ('FACTORY_PO', 'Factory PO'),
        ('SAMPLE_PO', 'Sample PO'),

    )


    case = models.ForeignKey(Case, on_delete=models.CASCADE, related_name='documents')
    document_type = models.CharField(max_length=20, choices=DOCUMENT_TYPE)
    file = models.FileField(upload_to='documents/')
    uploaded_at = models.DateTimeField(auto_now_add=True)
    bid_id = models.OneToOneField('supply.Bid', on_delete=models.CASCADE, null=True, blank=True, related_name='sample_documents')

    class Meta:
        ordering = ['-uploaded_at']

    def __str__(self):
        return f"{self.case.id} - {self.get_document_type_display()}"


class QCEntry(models.Model):
    case = models.ForeignKey(Case, on_delete=models.CASCADE, related_name='qc_entries')
    description = models.TextField()  # QC description from Account Manager
    is_done = models.BooleanField(default=False)  # Status field, initially false
    document = models.FileField(upload_to='qc_documents/', null=True, blank=True)  # Document upload field
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    verified_by_am = models.BooleanField(default=False)  # Verified by Account Manager  
    
    def __str__(self):
        return f"QC for {self.case} - {self.description[:20]}"



class Dispatch(models.Model):
    STATUS_CHOICES = [
        ('in_production', 'In Production'),
        ('packing', 'Packing'),
        ('dispatched', 'Dispatched')
    ]
    DELIVERY_TYPE_CHOICES = [
        ('faoud_delivers', 'Faoud Delivers'),
        ('self_delivery', 'Self Delivery'),
    ]
    
    case = models.ForeignKey(Case, on_delete=models.CASCADE, related_name='dispatch')
    # Address is chosen after setting delivery type, so allow nulls initially
    address = models.ForeignKey(
        Address,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        help_text="Set after selecting delivery type."
    )
    manufacturing_status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='in_production')
    dispatch_date = models.DateTimeField(null=True, blank=True)
    tracking_number = models.CharField(max_length=255, blank=True, null=True)
    updated_by = models.ForeignKey(User, on_delete=models.CASCADE)
    
    # New fields
    # Initially unset; Brand Owner selects via set-delivery-type endpoint.
    # Was previously non-null with a default. Requirement changed so we allow null.
    delivery_type = models.CharField(
        max_length=20,
        choices=DELIVERY_TYPE_CHOICES,
        null=True,
        blank=True,
        help_text='Select how the order will be delivered: Faoud Delivers or Self Delivery. Nullable until first set by Brand Owner.'
    )
    delivery_datetime = models.DateTimeField(
        null=True,
        blank=True,
        help_text='Planned delivery date and time.'
    )
    delivery_initiated = models.BooleanField(
        default=False,
        help_text='Marks that delivery workflow has been initiated.'
    )
    packing_details = models.TextField(
        null=True,
        blank=True,
        help_text='Optional packing notes/details.'
    )
    picked_up = models.BooleanField(
        default=False,
        help_text='Factory Owner marks when the shipment is picked up.'
    )
    picked_up_marked_by = models.ForeignKey(
        'user.FactoryOwner',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='picked_up_dispatches',
        help_text='Factory Owner who marked the pickup.'
    )
    # Selected pickup slot (chosen by Account Manager)
    selected_pickup_slot = models.ForeignKey(
        'utils.PickupSlot',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='selected_for_dispatch',
        help_text='Pickup slot chosen by Account Manager.'
    )

    def __str__(self):
        return f"Dispatch for Case: {self.case.id} | Status: {self.manufacturing_status}"

    def save(self, *args, **kwargs):
        """
        Custom save to gracefully handle legacy DB schema where a
        NOT NULL column named 'delivery_service' may still exist.

        If a create fails due to that constraint, do a targeted raw
        INSERT including a fallback value for 'delivery_service'.
        This avoids a schema migration while letting the app proceed.
        """
        try:
            with transaction.atomic():
                return super().save(*args, **kwargs)
        except IntegrityError as e:
            msg = str(e)
            if 'delivery_service' not in msg:
                # Unknown integrity error; re-raise
                raise

            # Only attempt raw insert on initial create (no primary key yet)
            if getattr(self, self._meta.pk.attname):
                raise

            table = self._meta.db_table
            # Discover available columns in the current DB table
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT column_name
                    FROM information_schema.columns
                    WHERE table_schema = 'public' AND table_name = %s
                    """,
                    [table.split('.')[-1]]
                )
                existing_cols = {row[0] for row in cursor.fetchall()}

            # Build column -> value mapping from model fields
            colvals = {}
            for field in self._meta.concrete_fields:
                col = field.column  # respects *_id for FK
                # Skip AutoField PK to let DB assign on insert
                if field.primary_key:
                    continue
                if col in existing_cols:
                    colvals[col] = getattr(self, field.attname)

            # If legacy column exists and is NOT NULL, provide a safe fallback
            # Use business value if present, else default to 'faoud_delivers'
            if 'delivery_service' in existing_cols:
                # Legacy column appears to be VARCHAR(10); map longer canonical values.
                # Provide terse tokens so inserts don't fail on length.
                mapping = {
                    'faoud_delivers': 'faoud',
                    'self_delivery': 'self'
                }
                fallback = mapping.get(self.delivery_type) if self.delivery_type else None
                colvals['delivery_service'] = fallback or 'faoud'

            # Compose INSERT with RETURNING id
            cols = list(colvals.keys())
            placeholders = ", ".join(["%s"] * len(cols))
            collist = ", ".join([f'"{c}"' for c in cols])

            sql = f'INSERT INTO {table} ({collist}) VALUES ({placeholders}) RETURNING id'

            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute(sql, [colvals[c] for c in cols])
                    new_id = cursor.fetchone()[0]
            # Assign PK and mark as saved without re-triggering insert
            setattr(self, self._meta.pk.attname, new_id)
            return None


class PickupSlot(models.Model):
    """
    Possible pickup slots created by Factory Owner for a given dispatch.
    """
    dispatch = models.ForeignKey(
        Dispatch,
        related_name='pickup_slots',
        on_delete=models.CASCADE
    )
    start_time = models.DateTimeField()
    end_time = models.DateTimeField()
    created_by = models.ForeignKey(
        'user.FactoryOwner',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='created_pickup_slots'
    )
    notes = models.CharField(max_length=255, null=True, blank=True)
    is_active = models.BooleanField(default=True)

    def clean(self):
        # Basic validation: ensure end_time is after start_time
        if self.start_time and self.end_time and self.end_time <= self.start_time:
            from django.core.exceptions import ValidationError
            raise ValidationError({'end_time': 'End time must be after start time.'})

    class Meta:
        ordering = ['start_time']

    def __str__(self):
        return f"PickupSlot for Dispatch {self.dispatch_id}: {self.start_time} - {self.end_time}"

        
