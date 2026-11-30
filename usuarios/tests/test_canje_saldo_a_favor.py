from datetime import date, time
from decimal import Decimal

import pytest

from usuarios.factories import ServicioFactory, UsuarioFactory
from usuarios.models import (
    ConfiguracionSistema,
    InteresTurnoLiberado,
    Turno,
)
from usuarios.serializers import TurnoSerializer
from usuarios.turno_service import ReofertaAutomaticaService


def _preparar_canje(precio_servicio, pago_anterior):
    config = ConfiguracionSistema.get_solo()
    config.porcentaje_descuento_reoferta = 39
    config.save()

    peluquero = UsuarioFactory(rol__nombre='Peluquero')
    cliente = UsuarioFactory(rol__nombre='Cliente')
    servicio = ServicioFactory(precio=precio_servicio, duracion=30)

    turno_anterior = Turno.objects.create(
        fecha=date(2026, 12, 5),
        hora=time(10, 0),
        peluquero=peluquero,
        cliente=cliente,
        estado='RESERVADO',
        tipo_pago='TOTAL',
        medio_pago='MERCADO_PAGO',
        monto_total=Decimal(str(pago_anterior)),
        monto_seña=Decimal(str(pago_anterior)),
    )
    turno_anterior.servicios.set([servicio])

    turno_liberado = Turno.objects.create(
        fecha=date(2026, 12, 10),
        hora=time(10, 0),
        peluquero=peluquero,
        estado='CANCELADO',
        token_reoferta='token-canje-test',
    )

    interes = InteresTurnoLiberado.objects.create(
        cliente=cliente,
        servicio=servicio,
        peluquero=peluquero,
        fecha_deseada=date(2026, 12, 10),
        hora_deseada=time(10, 0),
        turno_liberado=turno_liberado,
        estado_oferta='enviada',
    )
    return interes, turno_liberado


@pytest.mark.django_db
def test_canje_guarda_saldo_a_favor_y_expone_en_serializer():
    # 5000 con 39% OFF = 3050. Pagó 10000 => sobran 6950.
    interes, turno_liberado = _preparar_canje(5000, 10000)

    ok, mensaje, saldo = ReofertaAutomaticaService.ejecutar_canje(interes, turno_liberado)
    assert ok is True, mensaje
    assert saldo == Decimal('6950.00')

    turno_canjeado = Turno.objects.get(obs_cancelacion='Turno obtenido por canje')
    assert turno_canjeado.monto_total == Decimal('3050.00')
    assert turno_canjeado.monto_seña == Decimal('3050.00')
    assert turno_canjeado.saldo_a_favor == Decimal('6950.00')

    data = TurnoSerializer(turno_canjeado).data
    assert Decimal(str(data['saldo_a_favor'])) == Decimal('6950.00')

    # Canjes viejos: se reconstruye desde el turno cancelado de origen
    Turno.objects.filter(pk=turno_canjeado.pk).update(saldo_a_favor=0)
    turno_canjeado.refresh_from_db()
    assert turno_canjeado.obtener_saldo_a_favor() == Decimal('6950.00')
    assert Decimal(str(TurnoSerializer(turno_canjeado).data['saldo_a_favor'])) == Decimal('6950.00')


@pytest.mark.django_db
def test_canje_sin_sobrante_deja_saldo_a_favor_en_cero():
    # 5000 con 39% OFF = 3050. Pagó 2000 => debe abonar diferencia, no hay saldo.
    interes, turno_liberado = _preparar_canje(5000, 2000)

    ok, mensaje, saldo = ReofertaAutomaticaService.ejecutar_canje(interes, turno_liberado)
    assert ok is True, mensaje
    assert saldo == Decimal('0.00')

    turno_canjeado = Turno.objects.get(obs_cancelacion='Turno obtenido por canje')
    assert turno_canjeado.saldo_a_favor == Decimal('0.00')
