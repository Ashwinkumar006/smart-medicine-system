from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("smartmed", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="auditlog",
            name="ip_address",
            field=models.CharField(blank=True, default="", max_length=64),
        ),
        migrations.CreateModel(
            name="LoginAttempt",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("username", models.CharField(db_index=True, max_length=150)),
                ("ip_address", models.CharField(default="unknown", max_length=64)),
                ("failed_count", models.PositiveIntegerField(default=0)),
                ("locked_until", models.DateTimeField(blank=True, db_index=True, null=True)),
                ("last_failed_at", models.DateTimeField(blank=True, null=True)),
            ],
            options={"unique_together": {("username", "ip_address")}},
        ),
    ]
