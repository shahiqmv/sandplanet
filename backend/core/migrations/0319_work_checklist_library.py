"""Load the work-checklist library it starts with (owner 2026-12-02).

Once only, and only the works not already there: from here on the library
is edited on the Quality page, and a later run must never put back what the
QA/QC lead changed or removed."""
from django.db import migrations


def load(apps, schema_editor):
    from core.work_checklist_library import templates
    Template = apps.get_model("core", "WorkChecklistTemplate")
    for row in templates():
        Template.objects.get_or_create(key=row["key"], defaults={
            "name": row["name"], "scope": row["scope"],
            "references": row["references"], "stages": row["stages"],
            "sort_order": row["sort_order"]})


class Migration(migrations.Migration):

    dependencies = [("core", "0318_work_checklists")]

    operations = [migrations.RunPython(load, migrations.RunPython.noop)]
