"""Platform monitoring tables: request statistics per hour and server errors (no RLS)."""


import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0003_audit_row_level_security"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="ErrorEvent",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("method", models.CharField(max_length=10)),
                ("path", models.CharField(max_length=300)),
                ("exception", models.CharField(max_length=200)),
                ("message", models.CharField(blank=True, max_length=500)),
                ("location", models.CharField(blank=True, max_length=300)),
                ("version", models.CharField(blank=True, max_length=64)),
                (
                    "user",
                    models.ForeignKey(
                        blank=True,
                        db_constraint=False,
                        null=True,
                        on_delete=django.db.models.deletion.DO_NOTHING,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "verbose_name": "server error",
                "ordering": ["-created_at"],
            },
        ),
        migrations.CreateModel(
            name="RequestStat",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("hour", models.DateTimeField()),
                ("area", models.CharField(max_length=10)),
                ("requests", models.PositiveIntegerField(default=0)),
                ("server_errors", models.PositiveIntegerField(default=0)),
                ("client_errors", models.PositiveIntegerField(default=0)),
                ("slow", models.PositiveIntegerField(default=0)),
                ("total_ms", models.BigIntegerField(default=0)),
                ("max_ms", models.PositiveIntegerField(default=0)),
            ],
            options={
                "verbose_name": "request statistic",
                "ordering": ["-hour", "area"],
                "constraints": [
                    models.UniqueConstraint(
                        fields=("hour", "area"), name="requeststat_hour_area"
                    )
                ],
            },
        ),
    ]
