from django.db import migrations, models


def set_from_company(apps, schema_editor):
    """Agreements already on file charged GST unless the customer was marked
    exempt, whatever the company's own standing. From here the agreement
    says: one keeps charging GST only where the company holds a GST TIN and
    its customer is not exempt."""
    Agreement = apps.get_model("core", "RentalAgreement")
    Param = apps.get_model("core", "CompanyParameter")
    p = Param.objects.filter(key="company_tin").first()
    registered = "GST" in str((p.value if p else "") or "").upper()
    if not registered:
        return
    Agreement.objects.filter(customer__gst_exempt=False).update(charge_gst=True)


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0314_trading_invoice_original"),
    ]

    operations = [
        migrations.AddField(
            model_name="rentalagreement",
            name="charge_gst",
            field=models.BooleanField(default=False),
        ),
        migrations.RunPython(set_from_company, migrations.RunPython.noop),
    ]
