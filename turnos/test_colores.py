import datetime
from io import StringIO

from django.core.management import call_command
from django.test import TestCase

from .colores import DIA, MANANA, NOCHE, TARDE, TONOS, VARIABLE, jornada, repartir
from .models import TipoTurno


def turno(codigo, *horas, **extra):
    campos = ['hora_inicio', 'hora_fin', 'hora_inicio_2', 'hora_fin_2']
    horario = {campo: datetime.time.fromisoformat(h) for campo, h in zip(campos, horas)}
    return TipoTurno(nombre=codigo, abreviatura=codigo, **horario, **extra)


def _luminancia(color):
    canales = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = (c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4 for c in canales)
    return .2126 * r + .7152 * g + .0722 * b


class GamaDeColoresTests(TestCase):
    def test_jornada_segun_horario(self):
        casos = [
            (MANANA, ('05:00', '14:00')), (MANANA, ('06:30', '15:00')), (MANANA, ('05:30', '06:30', '08:00', '12:00')),
            (TARDE, ('11:00', '17:00')), (TARDE, ('12:30', '19:00')),
            (NOCHE, ('14:00', '23:00')), (NOCHE, ('16:00', '00:00')), (NOCHE, ('19:00', '07:00')),
            (DIA, ('08:00', '12:00', '14:00', '18:00')), (DIA, ('08:00', '18:00')), (VARIABLE, ()),
        ]
        for esperada, horas in casos:
            with self.subTest(horas=horas):
                self.assertEqual(jornada(turno('Z', *horas)), esperada)
        self.assertEqual(jornada(turno('HC', horas_variables=True)), VARIABLE)

    def test_tonos_sin_repetir_y_legibles(self):
        todos = [tono for gama in TONOS.values() for tono in gama]
        self.assertEqual(len(todos), len(set(todos)))
        for tono in todos:
            claro, oscuro = sorted((_luminancia(tono), _luminancia(TipoTurno(color=tono).color_texto)), reverse=True)
            self.assertGreaterEqual((claro + .05) / (oscuro + .05), 4.5, tono)

    def test_comando_solo_guarda_con_aplicar(self):
        for codigo in ('C1', 'C2'):
            turno(codigo, '05:00', '14:00', color='#000000').save()
        call_command('colorear_turnos', stdout=StringIO())
        self.assertEqual(set(TipoTurno.objects.values_list('color', flat=True)), {'#000000'})
        call_command('colorear_turnos', aplicar=True, stdout=StringIO())
        self.assertEqual(
            dict(TipoTurno.objects.values_list('abreviatura', 'color')), dict(zip(('C1', 'C2'), TONOS[MANANA])),
        )

    def test_si_la_gama_se_agota_repite(self):
        tipos = [TipoTurno(pk=i, abreviatura=f'Z{i}') for i in range(1, 5)]
        self.assertEqual(repartir(tipos)[tipos[3]], TONOS[VARIABLE][0])
