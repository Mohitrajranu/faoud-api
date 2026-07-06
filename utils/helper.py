# Helper function for generating PDFs
from decimal import Decimal
from django.template.loader import render_to_string
from django.core.files.base import ContentFile
from payments.models import UserFeature
from weasyprint import HTML
from decimal import Decimal

def generate_pdf(case, document_type):
    """
    Generates a PDF document (e.g., Proforma Invoice) for a given case and document type.
    Return a ContentFile with the PDF.
    """

    # Gather data similarly as above
    buyer = {
        'name': "Template Company Name",
        # case.brand_owner.company_name,
        'address': case.brand_owner.brands.first().office_address if case.brand_owner.brands.first() else None,
        'gstin': case.brand_owner.brands.first().gst_number if case.brand_owner.brands.first() else None,

    }
    seller = {
        'name': "Faoud Pvt. Ltd.",
        'address': "Turbhe Industrial, Navi Mumbai, Maharastra - 400076",
        'gstin': "29AABCU9603R1ZP",
    }

    # Document types could be "PROFORMA_INVOICE", "QUOTATION", etc.
    # For a PI (Proforma Invoice):
    invoice_number = f"{document_type}_{case.id}"
    invoice_date = case.start_date.strftime("%Y-%m-%d")

    # Fetch items
    user_features = user_features = UserFeature.objects.filter(case=case, is_active=True)
    items = []
    subtotal = Decimal('0.00')
    for uf in user_features:
        qty = uf.quantity
        price = uf.price
        line_total = price * qty
        items.append({
            'description': uf.feature.name,
            'hsn': '30049099',
            'quantity': qty,
            'unit_price': price,
            'line_total': line_total
        })
        subtotal += line_total

    # For a proforma invoice, you might just show indicative GST
    cgst_rate = Decimal('9')
    sgst_rate = Decimal('9')
    cgst_amount = (subtotal * cgst_rate / 100).quantize(Decimal('0.01'))
    sgst_amount = (subtotal * sgst_rate / 100).quantize(Decimal('0.01'))
    total_amount = subtotal + cgst_amount + sgst_amount

    context = {
        'seller': seller,
        'buyer': buyer,
        'invoice_number': invoice_number,
        'invoice_date': invoice_date,
        'items': items,
        'subtotal': subtotal,
        'cgst_rate': cgst_rate,
        'sgst_rate': sgst_rate,
        'cgst_amount': cgst_amount,
        'sgst_amount': sgst_amount,
        'total_amount': total_amount,
        'document_type': document_type
    }

    # Choose template based on the document type
    template_mapping = {
        'PROFORMA_INVOICE': 'documents/proforma_invoice.html',
        'QUOTATION': 'documents/quotation.html',  # If you have one
    }
    template_path = template_mapping.get(document_type, 'documents/proforma_invoice.html')

    html_content = render_to_string(template_path, context)
    pdf_file = HTML(string=html_content).write_pdf()

    file_name = f"{document_type}_Case_{case.id}.pdf"
    document_file = ContentFile(pdf_file, name=file_name)

    return document_file

