import datetime
import io
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from openpyxl import Workbook

from funcionarios.models import Cargo
from funcionarios.tests import crear_funcionario

from . import importar
from .models import Curso, RegistroCurso

D = datetime.datetime


def excel_de_prueba(filas, carnet=()):
    """Excel con la forma de la hoja «SEGUIMIENTO DE CURSOS»: dos cursos (lavado de manos y RCP básico)."""
    libro = Workbook()
    hoja = libro.active
    hoja.title = importar.HOJA
    hoja.append(['SEGUIMIENTO DE CURSOS DE FORMACIÓN CONTINUA - SEMAFORIZACIÓN'])
    hoja.append(['#', 'NOMBRE', 'CARGO', 'Lavado de manos.', None,
                 'Formación continua en reanimación cardio vascualr básico.', None, 'VENCIDOS'])
    hoja.append([None, None, None, 'INICIO', 'TERMINACION', 'INICIO', 'TERMINACION'])
    for numero, fila in enumerate(filas, start=1):
        hoja.append([numero, *fila])
    hoja.append([None, 'FUNCIONARIOS AL DÍA', None, 3])  # totales: no es un funcionario
    if carnet:
        hoja_carnet = libro.create_sheet(importar.HOJA_CARNET)
        hoja_carnet.append(['ITEM', 'NOMBRES', 'APELLIDOS', 'CC', 'CARGO'])
        for fila in carnet:
            hoja_carnet.append(fila)
    salida = io.BytesIO()
    libro.save(salida)
    return SimpleUploadedFile('cursos.xlsx', salida.getvalue())


class LeerValorTests(TestCase):
    def test_valores_del_excel(self):
        self.assertEqual(importar.leer_valor(D(2026, 2, 25)), datetime.date(2026, 2, 25))
        self.assertEqual(importar.leer_valor('N/A'), importar.NO_APLICA)
        self.assertEqual(importar.leer_valor('vigencia'), importar.NO_VENCE)
        self.assertEqual(importar.leer_valor('VIGENTE'), importar.NO_VENCE)
        self.assertEqual(importar.leer_valor(None), importar.VACIO)
        self.assertEqual(importar.leer_valor('05/011/2024'), datetime.date(2024, 11, 5))
        self.assertEqual(importar.leer_valor('pendiente'), 'pendiente')

    def test_nombre_del_curso(self):
        self.assertEqual(importar.nombre_del_curso('Formación continua en reanimación cardio vascualr básico.'),
                         'Reanimación cardiovascular básica')
        self.assertEqual(importar.nombre_del_curso(' Curso nuevo.'), 'Curso nuevo')


class ImportarCursosTests(TestCase):
    def setUp(self):
        self.admin = crear_funcionario('1000', es_administrador=True, nombres='Admin', apellidos='Jefe')
        self.enfermera = Cargo.objects.create(nombre='Enfermera')
        self.ana = crear_funcionario('2000', nombres='Ana María', apellidos='Pérez Gómez', cargo=self.enfermera.pk)
        self.luis = crear_funcionario('3000', nombres='Luis', apellidos='Rozo Flórez')
        self.client.force_login(self.admin.usuario)

    def _importar(self, archivo):
        return self.client.post(reverse('cursos:importar'), {'archivo': archivo})

    def test_importa_fechas_y_marca_cargos(self):
        archivo = excel_de_prueba([
            # Nombre sin tildes y en mayúsculas.
            ['ANA MARIA PEREZ GOMEZ', 'JEFE', D(2025, 1, 10), 'vigencia', D(2026, 2, 1), D(2027, 2, 1)],
            # Apellidos en otro orden; RCP no le aplica.
            ['LUIS FLOREZ ROZO', 'AUX', D(2026, 3, 1), D(2027, 3, 1), 'N/A', 'N/A'],
            ['PERSONA QUE NO EXISTE', 'AUX', D(2026, 3, 1), D(2027, 3, 1), 'N/A', 'N/A'],
        ])
        respuesta = self._importar(archivo)
        self.assertEqual(respuesta.status_code, 200)
        r = respuesta.context['r']
        self.assertEqual(r.registros_creados, 3)
        self.assertEqual(r.no_encontrados, [('PERSONA QUE NO EXISTE', 'AUX')])
        self.assertEqual(sorted(r.cursos_creados), ['Lavado de manos', 'Reanimación cardiovascular básica'])

        lavado = Curso.objects.get(nombre='Lavado de manos')
        rcp = Curso.objects.get(nombre='Reanimación cardiovascular básica')
        # Lavado de manos de Ana no vence.
        registro = RegistroCurso.objects.get(funcionario=self.ana, curso=lavado)
        self.assertEqual((registro.fecha_inicio, registro.fecha_terminacion), (datetime.date(2025, 1, 10), None))
        self.assertEqual(registro.estado, RegistroCurso.Estado.APROBADO)
        self.assertTrue(registro.importado)
        self.assertEqual(RegistroCurso.objects.get(funcionario=self.luis, curso=lavado).fecha_terminacion, datetime.date(2027, 3, 1))
        self.assertFalse(RegistroCurso.objects.filter(funcionario=self.luis, curso=rcp).exists())

        # Cargos: lavado de manos para los dos cargos; RCP solo para el de Ana.
        self.assertEqual(set(lavado.cargos.values_list('nombre', flat=True)), {'Enfermera', 'Auxiliar'})
        self.assertEqual(list(rcp.cargos.values_list('nombre', flat=True)), ['Enfermera'])

    def test_volver_a_importar_no_repite(self):
        filas = [['ANA MARIA PEREZ GOMEZ', 'JEFE', D(2025, 1, 10), D(2026, 1, 10), None, None]]
        self._importar(excel_de_prueba(filas))
        r = self._importar(excel_de_prueba(filas)).context['r']
        self.assertEqual((r.registros_creados, r.registros_existentes), (0, 1))
        self.assertEqual(RegistroCurso.objects.count(), 1)
        self.assertEqual(Curso.objects.count(), 2)

    def test_aplica_sin_registro_y_fechas_raras(self):
        r = self._importar(excel_de_prueba([
            # RCP vacío: le aplica pero no tiene registro. Lavado: inicio sin terminación, para revisar.
            ['ANA MARIA PEREZ GOMEZ', 'JEFE', D(2025, 1, 10), None, None, None],
        ])).context['r']
        self.assertEqual(r.registros_creados, 0)
        self.assertEqual(len(r.revisar), 1)
        self.assertEqual(r.revisar[0][1], 'Lavado de manos')
        self.assertTrue(Curso.objects.get(nombre='Reanimación cardiovascular básica').cargos.filter(pk=self.enfermera.pk).exists())

    def test_busca_por_cedula_de_la_hoja_de_carnet(self):
        archivo = excel_de_prueba(
            [['LUCHO ROZO', 'AUX', D(2026, 3, 1), D(2027, 3, 1), 'N/A', 'N/A']],
            carnet=[[1, 'LUCHO', 'ROZO', '3,000', 'AUX']],
        )
        r = self._importar(archivo).context['r']
        self.assertEqual(r.encontrados[0][1], self.luis)

    def test_nombre_igual_con_otra_cedula_no_se_carga(self):
        archivo = excel_de_prueba(
            [['LUIS ROZO FLOREZ', 'AUX', D(2026, 3, 1), D(2027, 3, 1), 'N/A', 'N/A']],
            carnet=[[1, 'LUIS', 'ROZO FLOREZ', 999999, 'AUX']],
        )
        r = self._importar(archivo).context['r']
        self.assertEqual(r.otra_cedula, [('LUIS ROZO FLOREZ', self.luis)])
        self.assertFalse(RegistroCurso.objects.exists())

    def test_archivo_sin_la_hoja(self):
        libro = Workbook()
        salida = io.BytesIO()
        libro.save(salida)
        respuesta = self._importar(SimpleUploadedFile('otro.xlsx', salida.getvalue()))
        self.assertIn('SEGUIMIENTO DE CURSOS', respuesta.context['error_archivo'])
        self.assertFalse(Curso.objects.exists())


class CursosAdminTests(TestCase):
    def setUp(self):
        self.admin = crear_funcionario('1000', es_administrador=True)
        self.client.force_login(self.admin.usuario)

    def test_agregar_y_marcar_cargos(self):
        respuesta = self.client.post(reverse('cursos:lista'), {'nombre': '  Toma   de muestras '})
        curso = Curso.objects.get()
        self.assertEqual(curso.nombre, 'Toma de muestras')
        self.assertRedirects(respuesta, reverse('cursos:editar', args=[curso.pk]))

        cargo = Cargo.objects.get(nombre='Auxiliar')
        self.client.post(reverse('cursos:editar', args=[curso.pk]), {'nombre': curso.nombre, 'cargos': [cargo.pk]})
        self.assertEqual(list(curso.cargos.all()), [cargo])
        self.assertContains(self.client.get(reverse('cursos:lista')), 'Auxiliar')

    def test_nombre_repetido(self):
        Curso.objects.create(nombre='Lavado de manos')
        respuesta = self.client.post(reverse('cursos:lista'), {'nombre': 'LAVADO DE MANOS'})
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(Curso.objects.count(), 1)

    def test_desactivar(self):
        curso = Curso.objects.create(nombre='Lavado de manos')
        self.client.post(reverse('cursos:estado', args=[curso.pk]))
        curso.refresh_from_db()
        self.assertFalse(curso.activo)

    def test_funcionario_no_entra(self):
        ana = crear_funcionario('2000')
        self.client.force_login(ana.usuario)
        self.assertEqual(self.client.get(reverse('cursos:lista')).status_code, 403)
        self.assertEqual(self.client.get(reverse('cursos:importar')).status_code, 403)


HOY = datetime.date(2026, 12, 1)


class NivelTests(TestCase):
    def test_niveles_por_dias(self):
        from .estado import Nivel, nivel_por_dias
        self.assertEqual(nivel_por_dias(61), Nivel.AL_DIA)
        self.assertEqual(nivel_por_dias(60), Nivel.VERDE)
        self.assertEqual(nivel_por_dias(31), Nivel.VERDE)
        self.assertEqual(nivel_por_dias(30), Nivel.ROJO)
        self.assertEqual(nivel_por_dias(16), Nivel.ROJO)
        self.assertEqual(nivel_por_dias(15), Nivel.URGENTE)
        self.assertEqual(nivel_por_dias(0), Nivel.URGENTE)
        self.assertEqual(nivel_por_dias(-1), Nivel.VENCIDO)


@mock.patch('cursos.views.timezone.localdate', return_value=HOY)
@mock.patch('cursos.context_processors.timezone.localdate', return_value=HOY)
class MisCursosTests(TestCase):
    def setUp(self):
        self.ana = crear_funcionario('2000', nombres='Ana')
        self.auxiliar = self.ana.cargo
        self.otro_cargo = Cargo.objects.create(nombre='Médico')
        self.lavado = Curso.objects.create(nombre='Lavado de manos')
        self.rcp = Curso.objects.create(nombre='RCP básico')
        self.muestras = Curso.objects.create(nombre='Toma de muestras')
        self.dolor = Curso.objects.create(nombre='Manejo del dolor')
        for curso in (self.lavado, self.rcp, self.muestras):
            curso.cargos.add(self.auxiliar)
        self.dolor.cargos.add(self.otro_cargo)
        self.client.force_login(self.ana.usuario)

    def _registro(self, curso, fin, inicio=datetime.date(2025, 1, 1), estado=RegistroCurso.Estado.APROBADO):
        return RegistroCurso.objects.create(funcionario=self.ana, curso=curso, fecha_inicio=inicio,
                                            fecha_terminacion=fin, estado=estado)

    def test_estados_y_aviso(self, *_):
        self._registro(self.lavado, None)                            # no se vence
        self._registro(self.rcp, HOY + datetime.timedelta(days=10))   # rojo urgente
        self._registro(self.rcp, HOY - datetime.timedelta(days=300))  # renovación anterior: no cuenta
        # Toma de muestras sin registro; manejo del dolor no es de su cargo.
        respuesta = self.client.get(reverse('cursos:mis_cursos'))
        estados = {e.curso.nombre: e for e in respuesta.context['estados']}
        self.assertEqual(set(estados), {'Lavado de manos', 'RCP básico', 'Toma de muestras'})
        self.assertEqual(estados['RCP básico'].texto, 'Vence en 10 días')
        self.assertEqual(estados['RCP básico'].color, 'rojo')
        self.assertEqual(estados['Lavado de manos'].texto, 'No se vence')
        self.assertEqual(estados['Toma de muestras'].texto, 'Sin registro')
        # Lo más grave primero.
        self.assertEqual(respuesta.context['estados'][0].curso, self.rcp)

        # El aviso sale en cualquier página, solo con el curso por vencer.
        calendario = self.client.get(reverse('calendario:mes'))
        self.assertEqual([a.curso for a in calendario.context['avisos_cursos']], [self.rcp])
        self.assertEqual(calendario.context['aviso_cursos_color'], 'rojo')
        self.assertContains(calendario, 'Tiene cursos vencidos o por vencer')

    def test_aviso_verde_a_dos_meses(self, *_):
        self._registro(self.lavado, HOY + datetime.timedelta(days=45))
        respuesta = self.client.get(reverse('calendario:mes'))
        self.assertEqual(respuesta.context['aviso_cursos_color'], 'verde')
        self.assertContains(respuesta, 'Pronto se le vence un curso')

    def test_sin_aviso_con_mas_de_dos_meses(self, *_):
        self._registro(self.lavado, HOY + datetime.timedelta(days=90))
        respuesta = self.client.get(reverse('calendario:mes'))
        self.assertNotIn('avisos_cursos', respuesta.context)
        self.assertNotContains(respuesta, 'aviso-cursos')

    def test_vencido(self, *_):
        self._registro(self.lavado, HOY - datetime.timedelta(days=1))
        aviso = self.client.get(reverse('calendario:mes')).context['avisos_cursos'][0]
        self.assertEqual((aviso.texto, aviso.color), ('Vencido hace 1 día', 'rojo'))

    def test_registrar_renovacion_queda_pendiente(self, *_):
        self._registro(self.rcp, HOY + datetime.timedelta(days=10))
        url = reverse('cursos:renovar', args=[self.rcp.pk])
        respuesta = self.client.post(url, {'fecha_inicio': '2026-11-20', 'fecha_terminacion': '2027-11-20'})
        self.assertRedirects(respuesta, reverse('cursos:mis_cursos'))
        pendiente = RegistroCurso.objects.get(estado=RegistroCurso.Estado.PENDIENTE)
        self.assertEqual((pendiente.funcionario, pendiente.curso, pendiente.registrado_por), (self.ana, self.rcp, self.ana.usuario))

        # Mientras no se apruebe, sigue el aviso, y no puede registrar otra.
        estado = self.client.get(reverse('cursos:mis_cursos')).context['estados'][0]
        self.assertEqual((estado.curso, estado.pendiente), (self.rcp, pendiente))
        self.assertTrue(estado.con_aviso)
        self.client.post(url, {'fecha_inicio': '2026-11-21', 'fecha_terminacion': '2027-11-21'})
        self.assertEqual(RegistroCurso.objects.filter(estado=RegistroCurso.Estado.PENDIENTE).count(), 1)

        # La puede cancelar.
        self.client.post(reverse('cursos:cancelar_renovacion', args=[pendiente.pk]))
        self.assertFalse(RegistroCurso.objects.filter(pk=pendiente.pk).exists())

    def test_renovacion_debe_vencer_despues(self, *_):
        self._registro(self.rcp, HOY + datetime.timedelta(days=10))
        url = reverse('cursos:renovar', args=[self.rcp.pk])
        respuesta = self.client.post(url, {'fecha_inicio': '2026-11-20', 'fecha_terminacion': '2026-12-05'})
        self.assertIn('fecha_terminacion', respuesta.context['form'].errors)
        respuesta = self.client.post(url, {'fecha_inicio': '2027-12-20', 'fecha_terminacion': '2027-12-01'})
        self.assertIn('fecha_terminacion', respuesta.context['form'].errors)
        self.assertEqual(RegistroCurso.objects.count(), 1)

    def test_no_registra_cursos_ajenos_ni_cancela_de_otro(self, *_):
        # Manejo del dolor no es de su cargo ni lo tiene registrado.
        self.assertEqual(self.client.get(reverse('cursos:renovar', args=[self.dolor.pk])).status_code, 404)
        luis = crear_funcionario('3000', nombres='Luis')
        ajeno = RegistroCurso.objects.create(funcionario=luis, curso=self.rcp, fecha_terminacion=HOY)
        self.assertEqual(self.client.post(reverse('cursos:cancelar_renovacion', args=[ajeno.pk])).status_code, 404)

    def test_aprobada_no_se_cancela(self, *_):
        aprobado = self._registro(self.rcp, HOY + datetime.timedelta(days=10))
        self.client.post(reverse('cursos:cancelar_renovacion', args=[aprobado.pk]))
        self.assertTrue(RegistroCurso.objects.filter(pk=aprobado.pk).exists())


@mock.patch('cursos.views.timezone.localdate', return_value=HOY)
@mock.patch('cursos.context_processors.timezone.localdate', return_value=HOY)
class SeguimientoAdminTests(TestCase):
    def setUp(self):
        self.admin = crear_funcionario('1000', es_administrador=True, nombres='Admin', apellidos='Jefe',
                                       cargo=Cargo.objects.create(nombre='Gerente').pk)
        self.ana = crear_funcionario('2000', nombres='Ana', apellidos='Arias')
        self.luis = crear_funcionario('3000', nombres='Luis', apellidos='Lara')
        self.lavado = Curso.objects.create(nombre='Lavado de manos')
        self.rcp = Curso.objects.create(nombre='RCP básico')
        for curso in (self.lavado, self.rcp):
            curso.cargos.add(self.ana.cargo)
        self.client.force_login(self.admin.usuario)

    def _registro(self, funcionario, curso, dias, estado=RegistroCurso.Estado.APROBADO):
        return RegistroCurso.objects.create(
            funcionario=funcionario, curso=curso, fecha_inicio=datetime.date(2025, 1, 1),
            fecha_terminacion=HOY + datetime.timedelta(days=dias), estado=estado,
        )

    def test_resumen_y_pestanas(self, *_):
        self._registro(self.ana, self.lavado, -5)    # vencido
        self._registro(self.ana, self.rcp, 200)      # al día
        self._registro(self.luis, self.lavado, 20)   # por vencer; RCP sin registro
        respuesta = self.client.get(reverse('cursos:seguimiento'))
        resumen = {clave: cantidad for clave, _, cantidad in respuesta.context['resumen']}
        self.assertEqual(resumen, {'vencido': 1, 'por_vencer': 1, 'sin_registro': 0, 'al_dia': 0})
        filas = [(e.funcionario, e.curso) for e in respuesta.context['filas']]
        self.assertEqual(filas, [(self.ana, self.lavado), (self.luis, self.lavado)])  # lo vencido primero

        sin_registro = self.client.get(reverse('cursos:seguimiento'), {'ver': 'sin_registro'}).context['filas']
        self.assertEqual([(e.funcionario, e.curso) for e in sin_registro], [(self.luis, self.rcp)])
        self.assertEqual(len(self.client.get(reverse('cursos:seguimiento'), {'ver': 'todos'}).context['filas']), 4)

        # Filtro por nombre.
        filas = self.client.get(reverse('cursos:seguimiento'), {'ver': 'todos', 'q': 'Lara'}).context['filas']
        self.assertEqual({e.funcionario for e in filas}, {self.luis})

    def test_inactivos_no_aparecen(self, *_):
        self._registro(self.ana, self.lavado, -5)
        self.ana.usuario.is_active = False
        self.ana.usuario.save()
        self.assertEqual(self.client.get(reverse('cursos:seguimiento')).context['filas'], [])

    def test_ampliar_fecha(self, *_):
        self._registro(self.ana, self.lavado, 10)
        volver = reverse('cursos:seguimiento') + '?ver=todos'
        url = reverse('cursos:ampliar', args=[self.ana.pk, self.lavado.pk])
        respuesta = self.client.post(url, {'fecha_inicio': '2026-11-25', 'fecha_terminacion': '2027-11-25',
                                           'comentario': 'Trajo el certificado', 'siguiente': volver})
        self.assertRedirects(respuesta, volver)
        nuevo = RegistroCurso.objects.latest('creado')
        self.assertEqual((nuevo.estado, nuevo.revisado_por, nuevo.fecha_terminacion),
                         (RegistroCurso.Estado.APROBADO, self.admin.usuario, datetime.date(2027, 11, 25)))
        # El aviso de Ana desaparece.
        self.client.force_login(self.ana.usuario)
        self.assertNotIn('avisos_cursos', self.client.get(reverse('calendario:mes')).context)

    def test_ampliar_no_acepta_direccion_externa(self, *_):
        url = reverse('cursos:ampliar', args=[self.ana.pk, self.lavado.pk])
        respuesta = self.client.post(url, {'fecha_inicio': '2026-11-25', 'fecha_terminacion': '2027-11-25',
                                           'siguiente': 'https://otro-sitio.com/'})
        self.assertRedirects(respuesta, reverse('cursos:seguimiento'))

    def test_aprobar_renovacion_corrigiendo_fecha(self, *_):
        self._registro(self.ana, self.lavado, 10)
        pendiente = self._registro(self.ana, self.lavado, 400, estado=RegistroCurso.Estado.PENDIENTE)
        respuesta = self.client.get(reverse('cursos:seguimiento'))
        self.assertEqual(respuesta.context['renovaciones_pendientes'], 1)
        self.assertEqual(respuesta.context['pendientes'], 1)
        # Al querer ampliar, lo lleva a revisar la que ya registró el funcionario.
        respuesta = self.client.get(reverse('cursos:ampliar', args=[self.ana.pk, self.lavado.pk]))
        self.assertTrue(respuesta.url.startswith(reverse('cursos:revisar', args=[pendiente.pk])))

        self.client.post(reverse('cursos:revisar', args=[pendiente.pk]), {
            'fecha_inicio': '2026-11-20', 'fecha_terminacion': '2027-11-20', 'comentario': '', 'decision': 'aprobado',
        })
        pendiente.refresh_from_db()
        self.assertEqual((pendiente.estado, pendiente.fecha_terminacion, pendiente.revisado_por),
                         (RegistroCurso.Estado.APROBADO, datetime.date(2027, 11, 20), self.admin.usuario))
        self.assertEqual(self.client.get(reverse('cursos:seguimiento')).context['renovaciones_pendientes'], 0)

    def test_rechazar_renovacion(self, *_):
        self._registro(self.ana, self.lavado, 10)
        pendiente = self._registro(self.ana, self.lavado, 400, estado=RegistroCurso.Estado.PENDIENTE)
        fin = pendiente.fecha_terminacion
        self.client.post(reverse('cursos:revisar', args=[pendiente.pk]), {
            'fecha_inicio': '', 'fecha_terminacion': '', 'comentario': 'El certificado es de otro curso',
            'decision': 'rechazado',
        })
        pendiente.refresh_from_db()
        self.assertEqual((pendiente.estado, pendiente.comentario, pendiente.fecha_terminacion),
                         (RegistroCurso.Estado.RECHAZADO, 'El certificado es de otro curso', fin))
        # El funcionario ve que se la rechazaron; en su perfil ya no está el botón para registrar renovaciones.
        self.client.force_login(self.ana.usuario)
        respuesta = self.client.get(reverse('cursos:mis_cursos'))
        self.assertContains(respuesta, 'Renovación rechazada')
        self.assertContains(respuesta, 'El certificado es de otro curso')
        self.assertNotContains(respuesta, reverse('cursos:renovar', args=[self.lavado.pk]))

    def test_decision_invalida_y_ya_revisada(self, *_):
        pendiente = self._registro(self.ana, self.lavado, 400, estado=RegistroCurso.Estado.PENDIENTE)
        url = reverse('cursos:revisar', args=[pendiente.pk])
        self.assertEqual(self.client.post(url, {'decision': 'otra'}).status_code, 404)
        pendiente.estado = RegistroCurso.Estado.APROBADO
        pendiente.save()
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_funcionario_no_entra(self, *_):
        self.client.force_login(self.ana.usuario)
        for url in (reverse('cursos:seguimiento'), reverse('cursos:ampliar', args=[self.ana.pk, self.lavado.pk]),
                    reverse('cursos:seguimiento_excel'), reverse('cursos:seguimiento_pdf')):
            self.assertEqual(self.client.get(url).status_code, 403)

    def test_descargar_excel_con_filtros(self, *_):
        from openpyxl import load_workbook
        self._registro(self.ana, self.lavado, -5)
        self._registro(self.luis, self.lavado, 20)
        respuesta = self.client.get(reverse('cursos:seguimiento_excel'), {'ver': 'aviso', 'q': 'Lara'})
        self.assertEqual(respuesta.status_code, 200)
        self.assertIn('seguimiento_cursos_2026-12-01_aviso.xlsx', respuesta['Content-Disposition'])
        libro = load_workbook(io.BytesIO(respuesta.content))
        self.assertEqual(libro.sheetnames, ['Seguimiento', 'Por funcionario'])
        valores = [c for fila in libro['Seguimiento'].iter_rows(values_only=True) for c in fila if c]
        self.assertIn('Lara, Luis', valores)
        self.assertNotIn('Arias, Ana', valores)
        self.assertIn('Vence en 20 días', valores)
        # La hoja por funcionario tiene sus cursos en columnas, como el Excel de gestión humana.
        matriz = [c for fila in libro['Por funcionario'].iter_rows(values_only=True) for c in fila if c]
        self.assertIn('Con algún curso por vencer', matriz)
        self.assertIn('Sin registro', matriz)  # RCP de Luis

    def test_descargar_pdf(self, *_):
        self._registro(self.ana, self.lavado, -5)
        respuesta = self.client.get(reverse('cursos:seguimiento_pdf'), {'ver': 'todos'})
        self.assertEqual(respuesta['Content-Type'], 'application/pdf')
        self.assertTrue(respuesta.content.startswith(b'%PDF'))
        self.assertIn('seguimiento_cursos_2026-12-01_todos.pdf', respuesta['Content-Disposition'])
