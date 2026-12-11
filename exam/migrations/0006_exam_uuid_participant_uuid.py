import uuid

from django.db import migrations, models


def populate_uuids(apps, schema_editor):
    Exam = apps.get_model("exam", "Exam")
    for exam in Exam.objects.filter(uuid__isnull=True):
        exam.uuid = uuid.uuid4()
        exam.save(update_fields=["uuid"])

    Participant = apps.get_model("exam", "Participant")
    for participant in Participant.objects.filter(uuid__isnull=True):
        participant.uuid = uuid.uuid4()
        participant.save(update_fields=["uuid"])


class Migration(migrations.Migration):

    dependencies = [
        ("exam", "0005_participant_proctoring_log_participant_warning_count"),
    ]

    operations = [
        migrations.AddField(
            model_name="exam",
            name="uuid",
            field=models.UUIDField(db_index=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name="participant",
            name="uuid",
            field=models.UUIDField(db_index=True, editable=False, null=True),
        ),
        migrations.RunPython(populate_uuids, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="exam",
            name="uuid",
            field=models.UUIDField(db_index=True, default=uuid.uuid4, editable=False, unique=True),
        ),
        migrations.AlterField(
            model_name="participant",
            name="uuid",
            field=models.UUIDField(db_index=True, default=uuid.uuid4, editable=False, unique=True),
        ),
    ]
