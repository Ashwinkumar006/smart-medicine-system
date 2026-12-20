from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("smartmed", "0002_auth_hardening"),
    ]

    operations = [
        migrations.CreateModel(
            name="LiveQualityEpisode",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("stream_id", models.CharField(default="default", max_length=80)),
                ("defect_active", models.BooleanField(default=False)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("batch", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="live_quality_episodes", to="smartmed.batch")),
            ],
            options={"unique_together": (("batch", "stream_id"),)},
        ),
    ]
