"""Seguimiento de cursos en Excel y en PDF, con los mismos filtros de la página y los colores del semáforo."""
import io
from xml.sax.saxutils import escape

from django.conf import settings
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.drawing.image import Image as ImagenExcel
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import landscape, letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .estado import DIAS_ROJO, DIAS_URGENTE, DIAS_VERDE, Nivel, Resumen
from .models import Curso

LOGO = settings.BASE_DIR / 'static' / 'img' / 'logo.png'
LOGO_PROPORCION = 764 / 200  # ancho / alto de la imagen del logo
EMPRESA = 'Ures Medical Center IPS S.A.S'

AZUL_MARINO = '1F2A5C'
# (fondo, texto) de cada color del semáforo. Vencido y 15 días o menos van en rojo fuerte.
COLORES = {
    'rojo': ('FBECEA', 'C0392B'),
    'rojo_fuerte': ('C0392B', 'FFFFFF'),
    'verde': ('EEF7E8', '3F7A17'),
    'neutro': ('EEF2F5', '6B7680'),
}
COLORES_RESUMEN = {
    Resumen.VENCIDO: COLORES['rojo_fuerte'],
    Resumen.POR_VENCER: COLORES['rojo'],
    Resumen.SIN_REGISTRO: COLORES['neutro'],
    Resumen.AL_DIA: COLORES['verde'],
}
CONVENCIONES = (
    f'Verde: vence en {DIAS_VERDE} días o menos. Rojo: vence en {DIAS_ROJO} días o menos. '
    f'Rojo fuerte: vence en {DIAS_URGENTE} días o menos, o ya se venció. Gris: sin registro o al día.'
)


def color_de(estado):
    if estado.nivel in (Nivel.VENCIDO, Nivel.URGENTE):
        return 'rojo_fuerte'
    return estado.color


def _titulo(contexto):
    pestana = dict(contexto['pestanas'])[contexto['pestana']]
    return f'Seguimiento de cursos · {pestana}'


def _subtitulo(contexto):
    filtros = contexto['descripcion_filtros'] or 'Todas las áreas y cargos'
    return f'{filtros} · Corte: {contexto["hoy"]:%d/%m/%Y} · Generado el {timezone.localtime():%d/%m/%Y %H:%M}'


def _columnas_de_fila(estado):
    f = estado.funcionario
    vence = ''
    if estado.vigente:
        vence = estado.vigente.fecha_terminacion or 'No se vence'
    return [
        f'{f.apellidos}, {f.nombres}', f.numero_documento, str(f.cargo or ''), str(f.area or ''),
        estado.curso.nombre, estado.vigente.fecha_inicio if estado.vigente else None, vence,
        estado.dias, estado.texto,
        (f'Hasta {estado.pendiente.fecha_terminacion:%d/%m/%Y}' if estado.pendiente and estado.pendiente.fecha_terminacion
         else ''),
    ]


ENCABEZADOS_LISTA = ['Funcionario', 'Documento', 'Cargo', 'Área', 'Curso', 'Inicio', 'Vence', 'Días', 'Estado',
                     'Renovación por revisar']


# ---------- Excel ----------

def seguimiento_excel(contexto):
    libro = Workbook()
    fuente = lambda **kw: Font(name='Arial', **kw)  # noqa: E731
    borde = Border(*(Side(style='thin', color='BFBFBF'),) * 4)
    relleno = lambda clave: PatternFill('solid', fgColor=COLORES[clave][0])  # noqa: E731

    def encabezado(hoja, titulo, ancho_columnas):
        hoja.row_dimensions[1].height = 42
        if LOGO.exists():
            logo = ImagenExcel(str(LOGO))
            logo.height, logo.width = 50, int(50 * LOGO_PROPORCION)
            hoja.add_image(logo, 'A1')
        hoja['C1'] = titulo
        hoja['C1'].font = fuente(bold=True, size=14, color=AZUL_MARINO)
        hoja['C1'].alignment = Alignment(vertical='center')
        hoja['C2'] = _subtitulo(contexto)
        hoja['C2'].font = fuente(italic=True, size=9, color='666666')
        for col, ancho in enumerate(ancho_columnas, start=1):
            hoja.column_dimensions[get_column_letter(col)].width = ancho

    def fila_titulos(hoja, fila, textos, desde=1):
        for col, texto in enumerate(textos, start=desde):
            celda = hoja.cell(row=fila, column=col, value=texto)
            celda.font = fuente(bold=True, color='FFFFFF')
            celda.fill = PatternFill('solid', fgColor=AZUL_MARINO)
            celda.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
            celda.border = borde

    # --- Hoja 1: la lista de la pestaña elegida ---
    hoja = libro.active
    hoja.title = 'Seguimiento'
    encabezado(hoja, _titulo(contexto), [34, 14, 24, 22, 40, 12, 13, 8, 22, 22])
    fila = 4
    for clave, texto, cantidad in contexto['resumen']:
        hoja.cell(row=fila, column=1, value=texto).font = fuente(bold=True)
        celda = hoja.cell(row=fila, column=2, value=cantidad)
        fondo, color = COLORES_RESUMEN[clave]
        celda.fill = PatternFill('solid', fgColor=fondo)
        celda.font = fuente(bold=True, color=color)
        celda.alignment = Alignment(horizontal='center')
        fila += 1
    hoja.cell(row=fila, column=1, value=CONVENCIONES).font = fuente(italic=True, size=9, color='666666')

    fila_titulo = fila + 2
    fila_titulos(hoja, fila_titulo, ENCABEZADOS_LISTA)
    for i, estado in enumerate(contexto['filas'], start=fila_titulo + 1):
        for col, valor in enumerate(_columnas_de_fila(estado), start=1):
            celda = hoja.cell(row=i, column=col, value=valor)
            celda.font = fuente()
            celda.border = borde
            if col in (6, 7) and not isinstance(valor, str):
                celda.number_format = 'DD/MM/YYYY'
        estado_celda = hoja.cell(row=i, column=9)
        fondo, color = COLORES[color_de(estado)]
        estado_celda.fill = PatternFill('solid', fgColor=fondo)
        estado_celda.font = fuente(bold=True, color=color)
    if not contexto['filas']:
        hoja.cell(row=fila_titulo + 1, column=1, value='No hay cursos para mostrar con este filtro.').font = fuente(italic=True)
    hoja.freeze_panes = hoja.cell(row=fila_titulo + 1, column=2)
    hoja.auto_filter.ref = f'A{fila_titulo}:{get_column_letter(len(ENCABEZADOS_LISTA))}{max(fila_titulo + len(contexto["filas"]), fila_titulo + 1)}'

    # --- Hoja 2: como el Excel de gestión humana, un renglón por funcionario y dos columnas por curso ---
    matriz = libro.create_sheet('Por funcionario')
    cursos = list(Curso.objects.filter(activo=True))
    encabezado(matriz, 'Seguimiento de cursos por funcionario', [34, 24] + [12] * (2 * len(cursos)) + [26])
    fila_curso, fila_sub = 4, 5
    fila_titulos(matriz, fila_curso, ['Funcionario', 'Cargo'])
    fila_titulos(matriz, fila_sub, ['', ''])
    for i, curso in enumerate(cursos):
        col = 3 + 2 * i
        fila_titulos(matriz, fila_curso, [curso.nombre, None], desde=col)
        matriz.merge_cells(start_row=fila_curso, start_column=col, end_row=fila_curso, end_column=col + 1)
        for desplazamiento, texto in enumerate(('Inicio', 'Vence')):
            celda = matriz.cell(row=fila_sub, column=col + desplazamiento, value=texto)
            celda.font = fuente(bold=True, size=9)
            celda.alignment = Alignment(horizontal='center')
            celda.border = borde
    col_general = 3 + 2 * len(cursos)
    fila_titulos(matriz, fila_curso, ['Estado general'], desde=col_general)
    fila_titulos(matriz, fila_sub, [''], desde=col_general)
    for col in (1, 2, col_general):
        matriz.merge_cells(start_row=fila_curso, start_column=col, end_row=fila_sub, end_column=col)
    matriz.row_dimensions[fila_curso].height = 60

    for r, (funcionario, estados, general) in enumerate(contexto['por_funcionario'], start=fila_sub + 1):
        matriz.cell(row=r, column=1, value=f'{funcionario.apellidos}, {funcionario.nombres}').font = fuente()
        matriz.cell(row=r, column=2, value=str(funcionario.cargo or '')).font = fuente()
        por_curso = {e.curso.pk: e for e in estados if e.requerido}
        for i, curso in enumerate(cursos):
            col = 3 + 2 * i
            estado = por_curso.get(curso.pk)
            inicio = matriz.cell(row=r, column=col)
            vence = matriz.cell(row=r, column=col + 1)
            for celda in (inicio, vence):
                celda.border = borde
                celda.font = fuente(size=9)
                celda.alignment = Alignment(horizontal='center')
            if estado is None:
                inicio.value = vence.value = 'N/A'
                inicio.font = vence.font = fuente(size=9, color='999999')
                continue
            if estado.vigente:
                inicio.value = estado.vigente.fecha_inicio
                inicio.number_format = 'DD/MM/YYYY'
                vence.value = estado.vigente.fecha_terminacion or 'No se vence'
                vence.number_format = 'DD/MM/YYYY'
            else:
                vence.value = 'Sin registro'
            fondo, color = COLORES[color_de(estado)]
            vence.fill = PatternFill('solid', fgColor=fondo)
            vence.font = fuente(size=9, bold=True, color=color)
        celda = matriz.cell(row=r, column=col_general, value=Resumen.TEXTOS[general])
        fondo, color = COLORES_RESUMEN[general]
        celda.fill = PatternFill('solid', fgColor=fondo)
        celda.font = fuente(bold=True, color=color)
        celda.border = borde
    matriz.freeze_panes = matriz.cell(row=fila_sub + 1, column=3)

    salida = io.BytesIO()
    libro.save(salida)
    return salida.getvalue()


# ---------- PDF ----------

def _hex(clave, posicion):
    return colors.HexColor('#' + COLORES[clave][posicion])


def seguimiento_pdf(contexto):
    margen = 10 * mm
    azul = colors.HexColor('#' + AZUL_MARINO)
    titulo = ParagraphStyle('titulo', fontName='Helvetica-Bold', fontSize=13, textColor=azul, spaceAfter=2)
    texto = ParagraphStyle('texto', fontName='Helvetica', fontSize=7.5, textColor=colors.HexColor('#444444'))
    celda = ParagraphStyle('celda', fontName='Helvetica', fontSize=7, leading=8.5)

    alto_logo = 14 * mm
    encabezado = Table(
        [[
            Image(str(LOGO), width=alto_logo * LOGO_PROPORCION, height=alto_logo),
            [Paragraph(escape(_titulo(contexto)), titulo), Paragraph(escape(_subtitulo(contexto)), texto)],
        ]],
        colWidths=[alto_logo * LOGO_PROPORCION + 6 * mm, None],
        style=[('VALIGN', (0, 0), (-1, -1), 'MIDDLE'), ('LEFTPADDING', (0, 0), (0, 0), 0)],
        hAlign='LEFT',
    )

    # Resumen en una fila de cuadros con el color de cada estado.
    resumen = Table(
        [[Paragraph(f'<b>{cantidad}</b>  {escape(texto_resumen)}', celda) for _, texto_resumen, cantidad in contexto['resumen']]],
        hAlign='LEFT',
    )
    estilo_resumen = [('BOX', (i, 0), (i, 0), 0.5, colors.HexColor('#BFBFBF')) for i in range(len(contexto['resumen']))]
    for i, (clave, _, _) in enumerate(contexto['resumen']):
        fondo = colors.HexColor('#' + COLORES_RESUMEN[clave][0])
        estilo_resumen.append(('BACKGROUND', (i, 0), (i, 0), fondo))
    resumen.setStyle(TableStyle(estilo_resumen))

    encabezados = ['Funcionario', 'Cargo · Área', 'Curso', 'Inicio', 'Vence', 'Estado', 'Renovación por revisar']
    filas = [encabezados]
    estilo = [
        ('FONT', (0, 0), (-1, 0), 'Helvetica-Bold', 7.5),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('BACKGROUND', (0, 0), (-1, 0), azul),
        ('FONT', (0, 1), (-1, -1), 'Helvetica', 7),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('GRID', (0, 0), (-1, -1), 0.4, colors.HexColor('#9AA0B4')),
        ('ALIGN', (3, 0), (5, -1), 'CENTER'),
    ]
    for n, estado in enumerate(contexto['filas'], start=1):
        f = estado.funcionario
        vence = '—'
        if estado.vigente:
            vence = f'{estado.vigente.fecha_terminacion:%d/%m/%Y}' if estado.vigente.fecha_terminacion else 'No se vence'
        filas.append([
            Paragraph(escape(f'{f.apellidos}, {f.nombres}'), celda),
            Paragraph(escape(' · '.join(str(v) for v in (f.cargo, f.area) if v) or 'Sin cargo'), celda),
            Paragraph(escape(estado.curso.nombre), celda),
            f'{estado.vigente.fecha_inicio:%d/%m/%Y}' if estado.vigente and estado.vigente.fecha_inicio else '—',
            vence,
            estado.texto,
            f'Hasta {estado.pendiente.fecha_terminacion:%d/%m/%Y}' if estado.pendiente and estado.pendiente.fecha_terminacion else '',
        ])
        clave = color_de(estado)
        estilo += [('BACKGROUND', (5, n), (5, n), _hex(clave, 0)), ('TEXTCOLOR', (5, n), (5, n), _hex(clave, 1)),
                   ('FONT', (5, n), (5, n), 'Helvetica-Bold', 7)]
    if not contexto['filas']:
        filas.append(['No hay cursos para mostrar con este filtro.'] + [''] * (len(encabezados) - 1))
        estilo.append(('SPAN', (0, 1), (-1, 1)))

    ancho = landscape(letter)[0] - 2 * margen
    anchos = [55 * mm, 48 * mm, 62 * mm, 19 * mm, 19 * mm, 30 * mm]
    tabla = Table(filas, colWidths=anchos + [ancho - sum(anchos)], repeatRows=1)
    tabla.setStyle(TableStyle(estilo))

    salida = io.BytesIO()
    documento = SimpleDocTemplate(
        salida, pagesize=landscape(letter), leftMargin=margen, rightMargin=margen, topMargin=margen,
        bottomMargin=margen, title=_titulo(contexto), author='Control de Horas',
    )

    def pie(lienzo, doc):
        lienzo.saveState()
        lienzo.setFont('Helvetica', 7)
        lienzo.setFillColor(colors.HexColor('#777777'))
        lienzo.drawRightString(doc.pagesize[0] - margen, margen / 2, f'Página {doc.page}')
        lienzo.drawString(margen, margen / 2, f'{EMPRESA} · Control de Horas')
        lienzo.restoreState()

    documento.build(
        [encabezado, Spacer(1, 3 * mm), resumen, Spacer(1, 2 * mm), Paragraph(escape(CONVENCIONES), texto),
         Spacer(1, 3 * mm), tabla],
        onFirstPage=pie, onLaterPages=pie,
    )
    return salida.getvalue()
