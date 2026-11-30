from django.db import migrations
from django.db.models import F


def normalizar(apps, schema_editor):
    Turno = apps.get_model('usuarios', 'Turno')
    Turno.objects.filter(
        tipo_pago='SENA_50',
        monto_total__gt=0,
        monto_seña__gte=F('monto_total'),
    ).update(tipo_pago='TOTAL')


class Migration(migrations.Migration):

    dependencies = [
        ('usuarios', '0133_turno_saldo_a_favor'),
    ]

    operations = [
        migrations.RunPython(normalizar, migrations.RunPython.noop),
    ]
