from django.db.models.signals import post_save, pre_save
from django.dispatch import receiver
from django.forms import ValidationError
from .models import Brand, BrandVersion
from .serializers import BrandSerializer  # we’ll use it to dump json
from utils.middleware import get_current_request

@receiver(pre_save, sender=Brand)
def prevent_immutable_edit(sender, instance, **kwargs):
    if not instance.pk:
        return  # Skip new objects

    request = get_current_request()

    # ✅ Allow edit if it's coming from Django admin (staff users)
    if request and request.user.is_staff:
        return

    # ❌ Block other edits (API or unauthorized views)
    old = sender.objects.get(pk=instance.pk)
    for f in sender.IMMUTABLE_FIELDS:
        old_val = getattr(old, f)
        new_val = getattr(instance, f)
        if old_val and old_val != new_val:
            raise ValidationError({f: "This field cannot be edited once set."})

@receiver(post_save, sender=Brand)
def version_brand(sender, instance, created, **kwargs):
    data = BrandSerializer(instance).data
    BrandVersion.objects.create(
        brand=instance,
        snapshot=data,
        changed_by=getattr(instance, '_changed_by', None)
    )
