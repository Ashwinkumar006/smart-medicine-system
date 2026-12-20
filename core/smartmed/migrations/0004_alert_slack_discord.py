from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("smartmed", "0003_livequalityepisode"),
    ]

    operations = [
        migrations.AddField(
            model_name="alert",
            name="notified_slack",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="alert",
            name="notified_discord",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="alert",
            name="slack_log",
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name="alert",
            name="discord_log",
            field=models.TextField(blank=True),
        ),
    ]
