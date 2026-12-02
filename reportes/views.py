import datetime
import io
from urllib.parse import urlencode

from django.http import HttpResponse
from django.shortcuts import render
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from funcionarios.models import Area, Cargo
from funcionarios.permisos import administrador_requerido

from .clasificacion import FIN_NOCHE, INICIO_NOCHE
from .conteo import COLUMNAS_HORAS, CLAVES, conteo_liquidacion, conteo_semana, mes_calendario, mes_de_liquidacion, periodo_de_mes, semana_de


def _semana_elegida(request):
    try:
        fecha = datetime.date.fromisoformat(request.GET.get('semana', ''))
    except ValueError:
        fecha = timezone.localdate()
    return semana_de(fecha)


def _fecha(texto):
    try:
        return datetime.date.fromisoformat(texto)
    except (TypeError, ValueError):
        return None


def _periodo_elegido(request, lunes):
    """(año, mes, desde, hasta) del periodo a liquidar.

    Por defecto, el periodo del mes en que se liquida la semana elegida (por semanas completas, ver periodo_de_mes);
    con ?mes=AAAA-MM, el de ese mes; y las fechas ?desde= y ?hasta= escritas a mano reemplazan las del mes.
    """
    anio, mes = mes_de_liquidacion(lunes)
    elegido = request.GET.get('mes', '')
    if len(elegido) == 7 and elegido[:4].isdigit() and elegido[5:].isdigit() and 1 <= int(elegido[5:]) <= 12:
        anio, mes = int(elegido[:4]), int(elegido[5:])
    desde, hasta = periodo_de_mes(anio, mes)
    desde = _fecha(request.GET.get('desde')) or desde
    hasta = _fecha(request.GET.get('hasta')) or hasta
    if desde > hasta:
        desde, hasta = hasta, desde
    hasta = min(hasta, desde + datetime.timedelta(days=370))  # a lo sumo un año
    return anio, mes, desde, hasta


def _area_elegida(request):
    area = request.GET.get('area', '')
    return Area.objects.filter(pk=area).first() if area.isdigit() else None


def _cargo_elegido(request):
    cargo = request.GET.get('cargo', '')
    return Cargo.objects.filter(pk=cargo).first() if cargo.isdigit() else None


def _celdas(horas):
    """(valor, clase css) de cada columna de horas, en orden."""
    return [(horas[c], CLASES.get(c, '')) for c in CLAVES]


# Columnas resaltadas en la tabla y en el Excel.
CLASES = {'recargo_nocturno': 'recargo', 'recargo_nocturno_festivo': 'recargo', 'total_horas': 'total'}


@administrador_requerido
def conteo(request):
    """Conteo de horas de una semana (lunes a domingo) con las columnas del formato de nómina."""
    lunes, domingo = _semana_elegida(request)
    area = _area_elegida(request)
    cargo = _cargo_elegido(request)
    filas, totales, total_general = conteo_semana(lunes, area, cargo)
    anio, mes, desde, hasta = _periodo_elegido(request, lunes)

    # Filas agrupadas por funcionario, con su total al final. Los valores van en el orden de las columnas.
    grupos = []
    for fila in filas:
        if not grupos or grupos[-1]['funcionario'] != fila['funcionario']:
            total = totales[fila['funcionario']]
            grupos.append({'funcionario': fila['funcionario'], 'filas': [], 'total': _celdas(total)})
        grupos[-1]['filas'].append({**fila, 'valores': _celdas(fila['horas'])})

    return render(request, 'reportes/conteo.html', {
        'lunes': lunes,
        'domingo': domingo,
        'anterior': lunes - datetime.timedelta(days=7),
        'siguiente': lunes + datetime.timedelta(days=7),
        'hoy': timezone.localdate(),
        'areas': Area.objects.filter(activo=True),
        'area': area,
        'cargos': Cargo.objects.filter(activo=True),
        'cargo': cargo,
        # Área y cargo elegidos, para no perderlos al cambiar de semana o descargar el Excel.
        'filtros': urlencode({clave: valor.pk for clave, valor in (('area', area), ('cargo', cargo)) if valor}),
        'mes': f'{anio:04d}-{mes:02d}',
        'desde': desde,
        'hasta': hasta,
        'grupos': grupos,
        'columnas': COLUMNAS_HORAS,
        'total_general': _celdas(total_general),
        'inicio_noche': INICIO_NOCHE,
        'fin_noche': FIN_NOCHE,
    })


@administrador_requerido
def conteo_excel(request):
    """El mismo conteo en Excel, con el formato de la institución y totales con fórmulas."""
    lunes, domingo = _semana_elegida(request)
    area = _area_elegida(request)
    cargo = _cargo_elegido(request)
    filas, _, _ = conteo_semana(lunes, area, cargo)

    libro = Workbook()
    hoja = libro.active
    hoja.title = 'Conteo de horas'
    fuente = lambda **kw: Font(name='Arial', **kw)
    borde = Border(*(Side(style='thin', color='999999'),) * 4)

    filtro = ''.join(f' · {valor}' for valor in (area, cargo) if valor)
    hoja['A1'] = f'Conteo de horas · semana del {lunes:%d/%m/%Y} al {domingo:%d/%m/%Y}{filtro}'
    hoja['A1'].font = fuente(bold=True, size=13)
    hoja['A2'] = (f'Nocturna: {INICIO_NOCHE:%H:%M} a {FIN_NOCHE:%H:%M}. Festivo: domingos y festivos. '
                  'Horas extra: solicitudes aprobadas y horas de turno que pasan de la jornada semanal del cargo. Recargos, diurna festivo y nocturnas festivas: turnos asignados. '
                  'Total horas: turnos más horas extra aprobadas.')
    hoja['A2'].font = fuente(italic=True, size=9, color='666666')

    encabezados = [(None, t) for t in ('FECHA', 'NOMBRE', 'SECCION', 'ACTIVIDAD')] + COLUMNAS_HORAS
    fila_encabezado = 4
    for col, (clave, texto) in enumerate(encabezados, start=1):
        celda = hoja.cell(row=fila_encabezado, column=col, value=texto)
        celda.font = fuente(bold=True)
        celda.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
        celda.border = borde
        celda.fill = PatternFill('solid', fgColor='D9D9D9' if CLASES.get(clave) else 'FFFFFF')
    hoja.row_dimensions[fila_encabezado].height = 45
    for col, ancho in enumerate([12, 32, 22, 30] + [14] * len(COLUMNAS_HORAS), start=1):
        hoja.column_dimensions[get_column_letter(col)].width = ancho

    primera = fila_encabezado + 1
    for i, fila in enumerate(filas):
        r = primera + i
        valores = [fila['fecha'], fila['funcionario'].nombre_completo, fila['seccion'], fila['actividad']]
        valores += [fila['horas'][clave] for clave in CLAVES]
        for col, valor in enumerate(valores, start=1):
            celda = hoja.cell(row=r, column=col, value=valor)
            celda.font = fuente()
            celda.border = borde
            if col == 1:
                celda.number_format = 'DD/MM/YYYY'
            elif col > 4:
                celda.number_format = '0.00;-0.00;-'
    ultima = primera + len(filas) - 1

    fila_total = ultima + 1 if filas else primera
    hoja.cell(row=fila_total, column=4, value='TOTAL').font = fuente(bold=True)
    for col in range(5, 5 + len(COLUMNAS_HORAS)):
        letra = get_column_letter(col)
        celda = hoja.cell(row=fila_total, column=col, value=f'=SUM({letra}{primera}:{letra}{max(ultima, primera)})' if filas else 0)
        celda.font = fuente(bold=True)
        celda.number_format = '0.00;-0.00;-'
        celda.border = borde
    hoja.freeze_panes = hoja.cell(row=primera, column=1)

    _hoja_totales(libro, hoja, filas, primera, ultima, lunes, domingo, filtro, fuente, borde)
    anio, mes, desde, hasta = _periodo_elegido(request, lunes)
    _hoja_periodo(libro, desde, hasta, anio, mes, area, cargo, filtro, fuente, borde)

    salida = io.BytesIO()
    libro.save(salida)
    respuesta = HttpResponse(
        salida.getvalue(), content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )
    respuesta['Content-Disposition'] = f'attachment; filename="conteo_horas_{lunes:%Y-%m-%d}.xlsx"'
    return respuesta


def _hoja_totales(libro, detalle, filas, primera, ultima, lunes, domingo, filtro, fuente, borde):
    """Hoja con el total de horas de la semana por funcionario; suma con fórmulas la hoja del detalle."""
    hoja = libro.create_sheet('Total horas')
    hoja['A1'] = f'Total de horas · semana del {lunes:%d/%m/%Y} al {domingo:%d/%m/%Y}{filtro}'
    hoja['A1'].font = fuente(bold=True, size=13)

    fila_encabezado = 3
    encabezados = [(None, 'NOMBRE'), (None, 'SECCION')] + COLUMNAS_HORAS
    for col, (clave, texto) in enumerate(encabezados, start=1):
        celda = hoja.cell(row=fila_encabezado, column=col, value=texto)
        celda.font = fuente(bold=True)
        celda.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
        celda.border = borde
        celda.fill = PatternFill('solid', fgColor='D9D9D9' if CLASES.get(clave) else 'FFFFFF')
    hoja.row_dimensions[fila_encabezado].height = 45
    for col, ancho in enumerate([32, 22] + [14] * len(COLUMNAS_HORAS), start=1):
        hoja.column_dimensions[get_column_letter(col)].width = ancho

    # Un renglón por funcionario, en el mismo orden del detalle.
    personas = list(dict.fromkeys((f['funcionario'].nombre_completo, f['seccion']) for f in filas))
    nombres = f"'{detalle.title}'!$B${primera}:$B${max(ultima, primera)}"
    inicio = fila_encabezado + 1
    for i, (nombre, seccion) in enumerate(personas):
        r = inicio + i
        for col, valor in enumerate([nombre, seccion], start=1):
            celda = hoja.cell(row=r, column=col, value=valor)
            celda.font = fuente()
            celda.border = borde
        for j in range(len(COLUMNAS_HORAS)):
            letra = get_column_letter(5 + j)  # columna de la misma hora en el detalle
            rango = f"'{detalle.title}'!{letra}${primera}:{letra}${max(ultima, primera)}"
            celda = hoja.cell(row=r, column=3 + j, value=f'=SUMIF({nombres},$A{r},{rango})')
            celda.font = fuente()
            celda.number_format = '0.00;-0.00;-'
            celda.border = borde

    fila_total = inicio + len(personas)
    hoja.cell(row=fila_total, column=2, value='TOTAL').font = fuente(bold=True)
    for col in range(3, 3 + len(COLUMNAS_HORAS)):
        letra = get_column_letter(col)
        celda = hoja.cell(row=fila_total, column=col,
                          value=f'=SUM({letra}{inicio}:{letra}{fila_total - 1})' if personas else 0)
        celda.font = fuente(bold=True)
        celda.number_format = '0.00;-0.00;-'
        celda.border = borde
    hoja.freeze_panes = hoja.cell(row=inicio, column=2)


def _hoja_periodo(libro, desde, hasta, anio, mes, area, cargo, filtro, fuente, borde):
    """Hoja con el total del periodo por funcionario para liquidar el mes: recargos por semanas, total por mes."""
    renglones, _ = conteo_liquidacion(desde, hasta, anio, mes, area, cargo)
    primero, ultimo = mes_calendario(anio, mes)
    hoja = libro.create_sheet('Total periodo')
    hoja['A1'] = (f'Total de horas · horas extra y recargos del {desde:%d/%m/%Y} al {hasta:%d/%m/%Y} · '
                  f'total horas del {primero:%d/%m/%Y} al {ultimo:%d/%m/%Y}{filtro}')
    hoja['A1'].font = fuente(bold=True, size=13)
    hoja['A2'] = ('Horas extra y recargos: por semanas completas de lunes a domingo; cada semana va en el mes de su domingo, '
                  'y si el mes termina a mitad de semana esos días pasan al mes siguiente. TOTAL HORAS: el mes calendario completo.')
    hoja['A2'].font = fuente(italic=True, size=9, color='666666')

    fila_encabezado = 4
    encabezados = [(None, 'NOMBRE'), (None, 'SECCION')] + COLUMNAS_HORAS
    for col, (clave, texto) in enumerate(encabezados, start=1):
        celda = hoja.cell(row=fila_encabezado, column=col, value=texto)
        celda.font = fuente(bold=True)
        celda.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
        celda.border = borde
        celda.fill = PatternFill('solid', fgColor='D9D9D9' if CLASES.get(clave) else 'FFFFFF')
    hoja.row_dimensions[fila_encabezado].height = 45
    for col, ancho in enumerate([32, 22] + [14] * len(COLUMNAS_HORAS), start=1):
        hoja.column_dimensions[get_column_letter(col)].width = ancho

    inicio = fila_encabezado + 1
    for i, renglon in enumerate(renglones):
        r = inicio + i
        valores = [renglon['funcionario'].nombre_completo, renglon['seccion']] + [renglon['horas'][c] for c in CLAVES]
        for col, valor in enumerate(valores, start=1):
            celda = hoja.cell(row=r, column=col, value=valor)
            celda.font = fuente()
            celda.border = borde
            if col > 2:
                celda.number_format = '0.00;-0.00;-'

    fila_total = inicio + len(renglones)
    hoja.cell(row=fila_total, column=2, value='TOTAL').font = fuente(bold=True)
    for col in range(3, 3 + len(COLUMNAS_HORAS)):
        letra = get_column_letter(col)
        celda = hoja.cell(row=fila_total, column=col,
                          value=f'=SUM({letra}{inicio}:{letra}{fila_total - 1})' if renglones else 0)
        celda.font = fuente(bold=True)
        celda.number_format = '0.00;-0.00;-'
        celda.border = borde
    hoja.freeze_panes = hoja.cell(row=inicio, column=2)
