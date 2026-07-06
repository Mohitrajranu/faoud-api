from django.contrib import admin
from .models import Brand, Address, BrandVersion, Brief, Dispatch, Document, QCEntry, PickupSlot

class BriefAdmin(admin.ModelAdmin):
    list_display = ('id_name', 'added_by', 'date')
    search_fields = ('id_name', 'added_by')
    list_filter = ('added_by', 'date')
    ordering = ('-date',)

class AddressAdmin(admin.ModelAdmin):
    list_display = ('street', 'city', 'state', 'country', 'phone_number', 'email')
    search_fields = ('street', 'city', 'phone_number', 'email')
    list_filter = ('city', 'state', 'country')
    ordering = ('city',)
    
class BrandAdmin(admin.ModelAdmin):
    list_display = ('name',  'created_at', 'updated_at')
    list_filter = ('created_at',)
    ordering = ('-created_at',)

admin.site.register(Brand, BrandAdmin)
admin.site.register(Address, AddressAdmin)
admin.site.register(Brief, BriefAdmin)
admin.site.register(Dispatch)
admin.site.register(Document)
admin.site.register(QCEntry)
admin.site.register(PickupSlot)

# brand version
class BrandVersionAdmin(admin.ModelAdmin):
    list_display = ('brand', 'changed_by', 'created_at')
    list_filter = ('brand', 'changed_by', 'created_at')
    search_fields = ('brand__name', 'changed_by__username')
    ordering = ('-created_at',)

admin.site.register(BrandVersion, BrandVersionAdmin)

