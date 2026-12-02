import datetime
import io

from django.test import TestCase
from django.urls import reverse
from openpyxl import load_workbook

from funcionarios.models import Area, Cargo
from funcionarios.tests import crear_funcionario
from horas_extra.models import SolicitudHoraExtra
from turnos.models import AsignacionTurno, TipoTurno

from .clasificacion import DIURNA, DIURNA_FESTIVA, NOCTURNA, NOCTURNA_FESTIVA, clasificar, intervalo
from .conteo import conteo_liquidacion, conteo_periodo, conteo_semana, mes_de_liquidacion, periodo_de_mes, semana_de

# Semana del lunes 12 (festivo, Día de la Raza) al domingo 18 de octubre de 2026.
LUNES = datetime.date(2026, 10, 12)
MARTES = datetime.date(2026, 10, 13)
SABADO = datetime.date(2026, 10, 17)
DOMINGO = datetime.date(2026, 10, 18)
FESTIVOS = {LUNES}


def hora(h, m=0):
    return datetime.time(h, m)


class ClasificacionTests(TestCase):
    def _clasificar(self, fecha, inicio, fin):
        horas = clasificar(*intervalo(fecha, inicio, fin), FESTIVOS)
        return {categoria: valor for categoria, valor in horas.items() if valor}

    def test_corta_en_las_siete_de_la_noche(self):
        self.assertEqual(self._clasificar(MARTES, hora(18), hora(21)), {DIURNA: 1, NOCTURNA: 2})

    def test_corta_en_las_seis_de_la_manana(self):
        self.assertEqual(self._clasificar(MARTES, hora(5), hora(7, 30)), {NOCTURNA: 1, DIURNA: 1.5})

    def test_festivo_y_domingo(self):
        self.assertEqual(self._clasificar(LUNES, hora(8), hora(10)), {DIURNA_FESTIVA: 2})
        self.assertEqual(self._clasificar(DOMINGO, hora(18), hora(20)), {DIURNA_FESTIVA: 1, NOCTURNA_FESTIVA: 1})

    def test_pasa_la_medianoche_hacia_el_domingo(self):
        self.assertEqual(self._clasificar(SABADO, hora(22), hora(2)), {NOCTURNA: 2, NOCTURNA_FESTIVA: 2})

    def test_semana_de_lunes_a_domingo(self):
        self.assertEqual(semana_de(datetime.date(2026, 10, 15)), (LUNES, DOMINGO))


class ConteoSemanaTests(TestCase):
    def setUp(self):
        self.admin = crear_funcionario('1000', es_administrador=True, nombres='Admin', apellidos='Zuluaga')
        self.ana = crear_funcionario('2000', nombres='Ana', apellidos='Pérez')
        self.noche = TipoTurno.objects.create(nombre='Noche', abreviatura='N', hora_inicio=hora(19), hora_fin=hora(7))
        self.c1 = TipoTurno.objects.create(nombre='Ala A', abreviatura='C1', hora_inicio=hora(5), hora_fin=hora(14))
        self.hc = TipoTurno.objects.create(nombre='Disponibilidad', abreviatura='HC', horas_variables=True)

    def _extra(self, fecha, inicio, fin, estado=SolicitudHoraExtra.Estado.APROBADA):
        return SolicitudHoraExtra.objects.create(
            funcionario=self.ana, fecha=fecha, hora_inicio=inicio, hora_fin=fin, motivo='Paciente crítico', estado=estado,
        )

    def test_turnos_dan_recargo_y_solicitudes_aprobadas_dan_horas_extra(self):
        AsignacionTurno.objects.create(funcionario=self.ana, fecha=MARTES, tipo_turno=self.noche)
        AsignacionTurno.objects.create(funcionario=self.ana, fecha=DOMINGO, tipo_turno=self.c1)
        AsignacionTurno.objects.create(funcionario=self.ana, fecha=SABADO, tipo_turno=self.hc, horas=2)  # sin hora de inicio
        self._extra(MARTES, hora(7), hora(9))
        self._extra(LUNES, hora(18), hora(20))
        self._extra(SABADO, hora(14), hora(16), estado=SolicitudHoraExtra.Estado.PENDIENTE)

        filas, totales, total = conteo_semana(LUNES)

        por_fecha = {fila['fecha']: fila for fila in filas}
        self.assertEqual(set(por_fecha), {LUNES, MARTES, SABADO, DOMINGO})
        self.assertEqual(por_fecha[SABADO]['horas']['total_horas'], 2)  # HC 2h; la solicitud pendiente no cuenta
        self.assertEqual(por_fecha[MARTES]['horas']['total_horas'], 14)  # turno N de 12 h + 2 h extra
        self.assertEqual(por_fecha[LUNES]['horas']['extra_diurna_festiva'], 1)
        self.assertEqual(por_fecha[LUNES]['horas']['extra_nocturna_festiva'], 1)
        self.assertEqual(por_fecha[MARTES]['horas']['recargo_nocturno'], 11)  # 19:00 a 06:00
        self.assertEqual(por_fecha[MARTES]['horas']['extra_diurna'], 2)
        self.assertEqual(por_fecha[MARTES]['actividad'], 'N · Hora extra: Paciente crítico')
        self.assertEqual(por_fecha[DOMINGO]['horas']['recargo_nocturno'], 0)
        self.assertEqual(por_fecha[DOMINGO]['horas']['nocturna_festiva'], 1)  # 05:00 a 06:00
        self.assertEqual(por_fecha[DOMINGO]['horas']['recargo_nocturno_festivo'], 1)
        self.assertEqual(por_fecha[DOMINGO]['horas']['diurna_festivo'], 8)
        self.assertEqual(por_fecha[DOMINGO]['seccion'], 'Urgencias')
        self.assertEqual(totales[self.ana]['recargo_nocturno'], 11)
        self.assertEqual(total, {
            'extra_diurna': 2, 'extra_nocturna': 0, 'extra_diurna_festiva': 1, 'extra_nocturna_festiva': 1,
            'recargo_nocturno': 11, 'diurna_festivo': 8, 'nocturna_festiva': 1, 'recargo_nocturno_festivo': 1,
            'total_horas': 27,
        })

    def test_turno_de_cuatro_bloques(self):
        a1 = TipoTurno.objects.create(
            nombre='A1 (especial)', abreviatura='A1', hora_inicio=hora(5), hora_fin=hora(7),
            hora_inicio_2=hora(10, 30), hora_fin_2=hora(13), hora_inicio_3=hora(16), hora_fin_3=hora(18),
            hora_inicio_4=hora(22), hora_fin_4=hora(0),
        )
        AsignacionTurno.objects.create(funcionario=self.ana, fecha=MARTES, tipo_turno=a1)
        fila = conteo_semana(LUNES)[0][0]
        self.assertEqual(fila['horas']['total_horas'], 8.5)
        self.assertEqual(fila['horas']['recargo_nocturno'], 3)  # 05:00 a 06:00 y 22:00 a 00:00

    def test_filtra_por_seccion(self):
        AsignacionTurno.objects.create(funcionario=self.ana, fecha=MARTES, tipo_turno=self.noche)
        otra = Area.objects.create(nombre='Hospitalización')
        self.assertEqual(len(conteo_semana(LUNES)[0]), 1)
        self.assertEqual(conteo_semana(LUNES, otra)[0], [])

    def test_filtra_por_cargo(self):
        medico = Cargo.objects.create(nombre='Médico')
        sofia = crear_funcionario('3000', nombres='Sofía', cargo=medico.pk)
        AsignacionTurno.objects.create(funcionario=self.ana, fecha=MARTES, tipo_turno=self.noche)
        AsignacionTurno.objects.create(funcionario=sofia, fecha=MARTES, tipo_turno=self.c1)
        self.assertEqual([fila['funcionario'] for fila in conteo_semana(LUNES, cargo=medico)[0]], [sofia])

        self.client.force_login(self.admin.usuario)
        pagina = self.client.get(reverse('reportes:conteo'), {'semana': '2026-10-15', 'cargo': medico.pk})
        self.assertEqual([grupo['funcionario'] for grupo in pagina.context['grupos']], [sofia])
        self.assertContains(pagina, f'<input type="hidden" name="cargo" value="{medico.pk}">')  # el Excel sale con el mismo filtro
        archivo = self.client.get(reverse('reportes:conteo_excel'), {'semana': '2026-10-15', 'cargo': medico.pk})
        self.assertTrue(load_workbook(io.BytesIO(archivo.content))['Conteo de horas']['A1'].value.endswith(' · Médico'))

    def test_horas_que_pasan_la_jornada_semanal_son_extra(self):
        enfermero = Cargo.objects.create(nombre='Enfermero Profesional', jornada_semanal=42)
        luis = crear_funcionario('3000', nombres='Luis', cargo=enfermero.pk)
        x1 = TipoTurno.objects.create(nombre='Ala A (LMV)', abreviatura='X1', hora_inicio=hora(14), hora_fin=hora(23))
        e = TipoTurno.objects.create(nombre='Extramural', abreviatura='E', horas_variables=True, pide_hora_inicio=True)
        # Martes a sábado X1 (5 × 9 = 45 h) más 2 h de extramural: pasa de 42 h el sábado a las 20:00.
        for dia in range(13, 18):
            AsignacionTurno.objects.create(funcionario=luis, fecha=datetime.date(2026, 10, dia), tipo_turno=x1)
        AsignacionTurno.objects.create(funcionario=luis, fecha=MARTES, tipo_turno=e, horas=2, hora_inicio=hora(8))
        # Ana no tiene jornada en su cargo: sus 45 h no dan extras por jornada.
        Cargo.objects.filter(pk=self.ana.cargo_id).update(jornada_semanal=None)
        for dia in range(13, 18):
            AsignacionTurno.objects.create(funcionario=self.ana, fecha=datetime.date(2026, 10, dia), tipo_turno=x1)

        filas, totales, _ = conteo_semana(LUNES)
        sabado = next(f for f in filas if f['funcionario'] == luis and f['fecha'] == SABADO)
        self.assertEqual(sabado['horas']['extra_nocturna'], 3)  # 20:00 a 23:00
        self.assertEqual(sabado['horas']['recargo_nocturno'], 1)  # 19:00 a 20:00, todavía dentro de la jornada
        self.assertEqual(sabado['actividad'], 'X1 · Extra: pasa de 42 h en la semana')
        self.assertEqual(totales[luis]['extra_nocturna'], 3)
        self.assertEqual(totales[luis]['total_horas'], 47)
        self.assertEqual(totales[self.ana]['extra_nocturna'], 0)
        self.assertEqual(totales[self.ana]['recargo_nocturno'], 20)

    def test_extra_por_jornada_de_dia(self):
        enfermero = Cargo.objects.create(nombre='Enfermero Profesional', jornada_semanal=42)
        luis = crear_funcionario('3000', nombres='Luis', cargo=enfermero.pk)
        # Martes a sábado C1 (5 × 9 = 45 h): el sábado de 11:00 a 14:00 es extra diurna.
        for dia in range(13, 18):
            AsignacionTurno.objects.create(funcionario=luis, fecha=datetime.date(2026, 10, dia), tipo_turno=self.c1)
        sabado = next(f for f in conteo_semana(LUNES)[0] if f['fecha'] == SABADO)
        self.assertEqual((sabado['horas']['extra_diurna'], sabado['horas']['extra_nocturna']), (3, 0))
        self.assertEqual(sabado['horas']['recargo_nocturno'], 1)  # 05:00 a 06:00

    def test_jornada_semanal_en_el_cargo(self):
        self.client.force_login(self.admin.usuario)
        cargo = Cargo.objects.create(nombre='Enfermero Profesional')
        self.assertEqual(cargo.jornada_semanal, 42)  # todos los cargos empiezan con 42 h
        respuesta = self.client.post(reverse('funcionarios:catalogo_editar', args=['cargos', cargo.pk]),
                                     {'nombre': 'Enfermero Profesional', 'jornada_semanal': '44'})
        self.assertRedirects(respuesta, reverse('funcionarios:catalogo', args=['cargos']))
        cargo.refresh_from_db()
        self.assertEqual(cargo.jornada_semanal, 44)
        self.assertContains(self.client.get(reverse('funcionarios:catalogo', args=['cargos'])), '44 h')

    def test_pantalla_solo_para_administradores(self):
        self.client.force_login(self.ana.usuario)
        self.assertEqual(self.client.get(reverse('reportes:conteo')).status_code, 403)

    def test_pantalla_y_excel(self):
        AsignacionTurno.objects.create(funcionario=self.ana, fecha=MARTES, tipo_turno=self.noche)
        self.client.force_login(self.admin.usuario)

        pagina = self.client.get(reverse('reportes:conteo'), {'semana': '2026-10-15'})
        self.assertEqual(pagina.context['lunes'], LUNES)
        self.assertContains(pagina, 'HORA EXTRA NOCTURNA FESTIVAS')
        self.assertContains(pagina, 'Pérez, Ana')

        archivo = self.client.get(reverse('reportes:conteo_excel'), {'semana': '2026-10-15'})
        self.assertEqual(archivo['Content-Disposition'], 'attachment; filename="conteo_horas_2026-10-12.xlsx"')
        libro = load_workbook(io.BytesIO(archivo.content))
        hoja = libro.active
        self.assertEqual([c.value for c in hoja[4]], [
            'FECHA', 'NOMBRE', 'SECCION', 'ACTIVIDAD', 'HORA EXTRA DIURNAS', 'HORA EXTRA NOCTURNA',
            'HORA EXTRA DIURNA FESTIVAS', 'HORA EXTRA NOCTURNA FESTIVAS', 'RECARGO NOCTURNO', 'DIURNA FESTIVO',
            'NOCTURNAS FESTIVAS', 'RECARGO NOCTURNO FESTIVO', 'TOTAL HORAS',
        ])
        self.assertEqual(hoja['I5'].value, 11)
        self.assertEqual(hoja['M5'].value, 12)
        self.assertEqual(hoja['M6'].value, '=SUM(M5:M5)')

        totales = libro['Total horas']
        self.assertEqual(totales['A4'].value, 'Ana Pérez')
        self.assertEqual(totales['K4'].value, "=SUMIF('Conteo de horas'!$B$5:$B$5,$A4,'Conteo de horas'!M$5:M$5)")
        self.assertEqual(totales['K5'].value, '=SUM(K4:K4)')


# Noviembre de 2026 termina el lunes 30: ese día se liquida en diciembre.
DOMINGO_29_NOV = datetime.date(2026, 11, 29)
LUNES_30_NOV = datetime.date(2026, 11, 30)


class PeriodoTests(TestCase):
    def setUp(self):
        self.admin = crear_funcionario('1000', es_administrador=True, nombres='Admin', apellidos='Zuluaga')
        self.ana = crear_funcionario('2000', nombres='Ana', apellidos='Pérez')
        self.c1 = TipoTurno.objects.create(nombre='Ala A', abreviatura='C1', hora_inicio=hora(5), hora_fin=hora(14))

    def test_el_mes_se_liquida_por_semanas_completas(self):
        self.assertEqual(periodo_de_mes(2026, 11), (datetime.date(2026, 10, 26), DOMINGO_29_NOV))
        self.assertEqual(periodo_de_mes(2026, 12), (LUNES_30_NOV, datetime.date(2026, 12, 27)))
        self.assertEqual(periodo_de_mes(2027, 1), (datetime.date(2026, 12, 28), datetime.date(2027, 1, 31)))
        self.assertEqual(periodo_de_mes(2026, 5)[1], datetime.date(2026, 5, 31))  # mayo termina en domingo
        self.assertEqual(mes_de_liquidacion(LUNES_30_NOV), (2026, 12))
        self.assertEqual(mes_de_liquidacion(DOMINGO_29_NOV), (2026, 11))
        self.assertEqual(mes_de_liquidacion(datetime.date(2026, 10, 31)), (2026, 11))  # sábado de la semana que termina en noviembre

    def test_los_dias_despues_del_ultimo_domingo_pasan_al_mes_siguiente(self):
        AsignacionTurno.objects.create(funcionario=self.ana, fecha=DOMINGO_29_NOV, tipo_turno=self.c1)
        AsignacionTurno.objects.create(funcionario=self.ana, fecha=LUNES_30_NOV, tipo_turno=self.c1)
        AsignacionTurno.objects.create(funcionario=self.ana, fecha=datetime.date(2026, 12, 28), tipo_turno=self.c1)

        noviembre, total = conteo_periodo(*periodo_de_mes(2026, 11))
        self.assertEqual([r['funcionario'] for r in noviembre], [self.ana])
        self.assertEqual(noviembre[0]['horas']['total_horas'], 9)  # solo el domingo 29
        self.assertEqual(noviembre[0]['horas']['diurna_festivo'], 8)
        self.assertEqual(total['total_horas'], 9)

        diciembre, _ = conteo_periodo(*periodo_de_mes(2026, 12))
        self.assertEqual(diciembre[0]['horas']['total_horas'], 9)  # el lunes 30 de noviembre; el 28 de diciembre va a enero
        self.assertEqual(diciembre[0]['horas']['recargo_nocturno'], 1)

    def test_extra_por_jornada_con_la_semana_completa_aunque_el_periodo_la_corte(self):
        enfermero = Cargo.objects.create(nombre='Enfermero Profesional', jornada_semanal=42)
        luis = crear_funcionario('3000', nombres='Luis', cargo=enfermero.pk)
        # Martes 24 a sábado 28 de noviembre C1 (5 × 9 = 45 h): el sábado de 11:00 a 14:00 es extra.
        for dia in range(24, 29):
            AsignacionTurno.objects.create(funcionario=luis, fecha=datetime.date(2026, 11, dia), tipo_turno=self.c1)
        renglones, _ = conteo_periodo(datetime.date(2026, 11, 28), datetime.date(2026, 12, 5))
        self.assertEqual(renglones[0]['horas']['extra_diurna'], 3)
        self.assertEqual(renglones[0]['horas']['total_horas'], 9)

    def test_pantalla_propone_el_periodo_y_excel_lo_suma(self):
        AsignacionTurno.objects.create(funcionario=self.ana, fecha=DOMINGO_29_NOV, tipo_turno=self.c1)
        AsignacionTurno.objects.create(funcionario=self.ana, fecha=LUNES_30_NOV, tipo_turno=self.c1)
        AsignacionTurno.objects.create(funcionario=self.ana, fecha=datetime.date(2026, 12, 2), tipo_turno=self.c1)
        self.client.force_login(self.admin.usuario)

        pagina = self.client.get(reverse('reportes:conteo'), {'semana': '2026-12-02'})
        self.assertEqual((pagina.context['mes'], pagina.context['desde'], pagina.context['hasta']),
                         ('2026-12', LUNES_30_NOV, datetime.date(2026, 12, 27)))
        self.assertContains(pagina, 'name="desde" value="2026-11-30"')

        # Sin fechas: el periodo del mes de la semana elegida. Columna G: recargo nocturno; K: total horas.
        archivo = self.client.get(reverse('reportes:conteo_excel'), {'semana': '2026-12-02'})
        hoja = load_workbook(io.BytesIO(archivo.content))['Total periodo']
        self.assertEqual(hoja['A1'].value, 'Total de horas · horas extra y recargos del 30/11/2026 al 27/12/2026 · '
                                           'total horas del 01/12/2026 al 31/12/2026')
        self.assertEqual([c.value for c in hoja[4]][:3], ['NOMBRE', 'SECCION', 'HORA EXTRA DIURNAS'])
        self.assertEqual((hoja['A5'].value, hoja['B5'].value), ('Ana Pérez', 'Urgencias'))
        self.assertEqual((hoja['G5'].value, hoja['K5'].value), (2, 9))  # recargo: 30 nov y 2 dic; total: solo 2 dic
        self.assertEqual(hoja['K6'].value, '=SUM(K5:K5)')

        # El mes propone las fechas; las fechas escritas a mano mandan en los recargos, el total sigue el mes.
        archivo = self.client.get(reverse('reportes:conteo_excel'), {'semana': '2026-12-02', 'mes': '2026-11'})
        hoja = load_workbook(io.BytesIO(archivo.content))['Total periodo']
        self.assertEqual((hoja['G5'].value, hoja['K5'].value), (0, 18))  # el 29 nov es domingo: va en nocturnas festivas; total: 29 y 30 nov
        archivo = self.client.get(reverse('reportes:conteo_excel'),
                                  {'semana': '2026-12-02', 'mes': '2026-11', 'desde': '2026-11-29', 'hasta': '2026-12-02'})
        hoja = load_workbook(io.BytesIO(archivo.content))['Total periodo']
        self.assertEqual(hoja['A1'].value, 'Total de horas · horas extra y recargos del 29/11/2026 al 02/12/2026 · '
                                           'total horas del 01/11/2026 al 30/11/2026')
        self.assertEqual((hoja['G5'].value, hoja['K5'].value), (2, 18))

    def test_total_horas_por_mes_calendario_y_recargos_por_semanas(self):
        # El lunes 30 de noviembre: su recargo va en diciembre, pero sus horas suman en el total de noviembre.
        AsignacionTurno.objects.create(funcionario=self.ana, fecha=LUNES_30_NOV, tipo_turno=self.c1)
        # El lunes 26 de octubre: su recargo va en noviembre, sus horas en el total de octubre.
        AsignacionTurno.objects.create(funcionario=self.ana, fecha=datetime.date(2026, 10, 26), tipo_turno=self.c1)

        noviembre, total = conteo_liquidacion(*periodo_de_mes(2026, 11), 2026, 11)
        self.assertEqual(noviembre[0]['horas']['recargo_nocturno'], 1)  # 26 oct, 05:00 a 06:00
        self.assertEqual(noviembre[0]['horas']['total_horas'], 9)  # 30 nov
        self.assertEqual((total['recargo_nocturno'], total['total_horas']), (1, 9))

        diciembre, _ = conteo_liquidacion(*periodo_de_mes(2026, 12), 2026, 12)
        self.assertEqual((diciembre[0]['horas']['recargo_nocturno'], diciembre[0]['horas']['total_horas']), (1, 0))
