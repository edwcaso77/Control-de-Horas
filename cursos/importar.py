"""Importa una sola vez la hoja «SEGUIMIENTO DE CURSOS» del Excel de gestión humana.

La hoja tiene una fila por funcionario y, por cada curso, dos columnas: INICIO y TERMINACION.
- Una fecha en TERMINACION: el curso vence ese día.
- «vigencia» o «vigente» en TERMINACION: el curso no se vence (por ejemplo, lavado de manos).
- «N/A» en las dos: el curso no le aplica.
- Las dos vacías: el curso le aplica pero no tiene registro.

Al funcionario se le busca por nombre; si no aparece, por la cédula de la hoja «LISTADO PARA CARNET INSTITUCION».
Con los cursos que le aplican a cada funcionario encontrado se marcan los cargos de cada curso (solo se agregan).
Se puede volver a importar: los registros que ya existen con las mismas fechas no se repiten.
"""
import datetime
import re
import unicodedata
from dataclasses import dataclass, field

from django.db import transaction
from openpyxl import load_workbook

from funcionarios.models import Funcionario

from .models import Curso, RegistroCurso

HOJA = 'SEGUIMIENTO DE CURSOS'
HOJA_CARNET = 'LISTADO PARA CARNET INSTITUCION'

# Palabras del encabezado del Excel → nombre del curso en el sistema (sin «Formación continua en…»).
NOMBRES_CURSOS = [
    ('VIOLENCIA SEXUAL', 'Atención a personas víctimas de violencia sexual'),
    ('DIALISIS RENAL', 'Atención de pacientes en diálisis renal'),
    ('AVANZAD', 'Reanimación cardiovascular avanzada'),
    ('BASIC', 'Reanimación cardiovascular básica'),
    ('HUMANIZACION', 'Humanización en servicios de salud'),
    ('LAVADO DE MANOS', 'Lavado de manos'),
    ('SEGURIDAD DEL PACIENTE', 'Seguridad del paciente'),
    ('HEMODIALISIS', 'Manejo de máquinas de hemodiálisis'),
    ('DOLOR', 'Manejo del dolor y cuidado paliativo'),
    ('TOMA DE MUESTRAS', 'Toma de muestras'),
    ('RESIDUOS', 'Manejo de residuos sólidos'),
]

NO_APLICA = 'no aplica'
NO_VENCE = 'no vence'
VACIO = 'vacío'


class ErrorDeArchivo(Exception):
    """El archivo no tiene la forma esperada."""


def normalizar(texto):
    """Mayúsculas, sin tildes y con un solo espacio: para comparar nombres escritos distinto."""
    sin_tildes = unicodedata.normalize('NFKD', str(texto or '')).encode('ascii', 'ignore').decode()
    return ' '.join(sin_tildes.upper().replace('.', ' ').split())


def nombre_del_curso(encabezado):
    clave = normalizar(encabezado)
    for palabras, nombre in NOMBRES_CURSOS:
        if palabras in clave:
            return nombre
    return ' '.join(str(encabezado).split()).rstrip('.')


def leer_valor(valor):
    """Fecha, NO_APLICA, NO_VENCE, VACIO o el texto tal cual si no se entiende."""
    if isinstance(valor, datetime.datetime):
        return valor.date()
    if isinstance(valor, datetime.date):
        return valor
    texto = ' '.join(str(valor or '').split())
    if not texto:
        return VACIO
    clave = normalizar(texto)
    if clave in ('N/A', 'NA', 'NO APLICA'):
        return NO_APLICA
    if clave.startswith('VIGEN'):
        return NO_VENCE
    # Fechas escritas como texto, incluso con un cero de más («05/011/2024»).
    partes = re.fullmatch(r'(\d{1,2})[/-](\d{1,3})[/-](\d{4})', texto)
    if partes:
        try:
            return datetime.date(int(partes[3]), int(partes[2]), int(partes[1]))
        except ValueError:
            pass
    return texto


def _documento(valor):
    """Solo los dígitos de la cédula (en el Excel a veces es número y a veces texto con comas)."""
    if isinstance(valor, float) and valor.is_integer():
        valor = int(valor)
    return re.sub(r'\D', '', str(valor or ''))


@dataclass
class FilaExcel:
    numero: int
    nombre: str
    cargo: str
    cursos: dict = field(default_factory=dict)  # nombre del curso → (inicio, terminación) ya leídos


def leer_hoja(archivo):
    """Devuelve (cursos en el orden del Excel, filas, {nombre normalizado: documento} de la hoja de carnet)."""
    try:
        libro = load_workbook(archivo, data_only=True, read_only=True)
    except Exception:
        raise ErrorDeArchivo('No se pudo leer el archivo. Debe ser un Excel (.xlsx).')
    if HOJA not in libro.sheetnames:
        raise ErrorDeArchivo(f'El archivo no tiene la hoja «{HOJA}».')

    filas_hoja = list(libro[HOJA].iter_rows(values_only=True))
    if len(filas_hoja) < 3:
        raise ErrorDeArchivo(f'La hoja «{HOJA}» está vacía.')
    encabezados, subtitulos = filas_hoja[1], filas_hoja[2]

    # Cada curso ocupa dos columnas: INICIO y TERMINACION.
    columnas = []
    for col in range(len(subtitulos) - 1):
        if normalizar(subtitulos[col]) == 'INICIO' and normalizar(subtitulos[col + 1]).startswith('TERMINACION'):
            if encabezados[col]:
                columnas.append((col, nombre_del_curso(encabezados[col])))
    if not columnas:
        raise ErrorDeArchivo(f'En la hoja «{HOJA}» no se encontraron las columnas INICIO y TERMINACION de los cursos.')

    filas = []
    for numero, valores in enumerate(filas_hoja[3:], start=4):
        # Solo las filas numeradas en la columna «#» son funcionarios (abajo están los totales y las convenciones).
        if not isinstance(valores[0], (int, float)) or not valores[1]:
            continue
        fila = FilaExcel(numero, ' '.join(str(valores[1]).split()), ' '.join(str(valores[2] or '').split()))
        for col, curso in columnas:
            fila.cursos[curso] = (leer_valor(valores[col]), leer_valor(valores[col + 1]))
        filas.append(fila)

    carnet = {}
    if HOJA_CARNET in libro.sheetnames:
        for valores in libro[HOJA_CARNET].iter_rows(min_row=2, values_only=True):
            if len(valores) >= 4 and valores[1] and _documento(valores[3]):
                carnet[normalizar(f'{valores[1]} {valores[2] or ""}')] = _documento(valores[3])
    libro.close()
    return [curso for _, curso in columnas], filas, carnet


def _unico(candidatos):
    return candidatos[0] if len(candidatos) == 1 else None


def _por_palabras(nombre, nombres):
    """El nombre cuyas palabras contienen a las del otro, o al revés (apellidos incompletos o en otro orden)."""
    palabras = set(nombre.split())
    return _unico([n for n in nombres if palabras <= set(n.split()) or set(n.split()) <= palabras])


def buscar_funcionario(nombre, por_nombre, por_documento, carnet):
    """Devuelve (funcionario, None) si lo encuentra, (None, funcionario parecido) si el nombre coincide pero la
    cédula de la hoja de carnet es otra, o (None, None) si no aparece. La cédula manda sobre el nombre."""
    clave = normalizar(nombre)
    cedula = carnet.get(clave) or carnet.get(_por_palabras(clave, carnet) or '')
    if cedula and cedula in por_documento:
        return por_documento[cedula], None
    parecido = por_nombre.get(clave) or por_nombre.get(_por_palabras(clave, por_nombre) or '')
    if parecido is None:
        return None, None
    if cedula and _documento(parecido.numero_documento) != cedula:
        return None, parecido
    return parecido, None


@dataclass
class Resultado:
    cursos_creados: list = field(default_factory=list)
    registros_creados: int = 0
    registros_existentes: int = 0
    encontrados: list = field(default_factory=list)      # (nombre en el Excel, funcionario, registros nuevos)
    no_encontrados: list = field(default_factory=list)   # (nombre en el Excel, cargo en el Excel)
    otra_cedula: list = field(default_factory=list)      # (nombre en el Excel, funcionario con nombre parecido)
    revisar: list = field(default_factory=list)          # (nombre en el Excel, curso, qué tiene)
    cargos_agregados: dict = field(default_factory=dict)  # curso → [cargos]
    sin_cargo: list = field(default_factory=list)        # funcionarios encontrados que no tienen cargo en el sistema


def importar(archivo, usuario=None):
    nombres_cursos, filas, carnet = leer_hoja(archivo)
    resultado = Resultado()
    funcionarios = list(Funcionario.objects.select_related('cargo'))
    por_nombre = {normalizar(f.nombre_completo): f for f in funcionarios}
    por_documento = {_documento(f.numero_documento): f for f in funcionarios}

    with transaction.atomic():
        cursos = {}
        for nombre in nombres_cursos:
            curso = Curso.objects.filter(nombre__iexact=nombre).first()
            if curso is None:
                curso = Curso.objects.create(nombre=nombre)
                resultado.cursos_creados.append(nombre)
            cursos[nombre] = curso

        for fila in filas:
            funcionario, parecido = buscar_funcionario(fila.nombre, por_nombre, por_documento, carnet)
            if parecido is not None:
                resultado.otra_cedula.append((fila.nombre, parecido))
                continue
            if funcionario is None:
                resultado.no_encontrados.append((fila.nombre, fila.cargo))
                continue
            if funcionario.cargo is None:
                resultado.sin_cargo.append(funcionario)

            nuevos = 0
            for nombre, (inicio, fin) in fila.cursos.items():
                curso = cursos[nombre]
                if inicio == NO_APLICA and fin == NO_APLICA:
                    continue
                # Le aplica: su cargo queda entre los que deben tener el curso.
                cargo = funcionario.cargo
                if cargo is not None and not curso.cargos.filter(pk=cargo.pk).exists():
                    curso.cargos.add(cargo)
                    resultado.cargos_agregados.setdefault(curso.nombre, []).append(cargo.nombre)
                if fin == VACIO and inicio in (VACIO, NO_APLICA):
                    continue  # le aplica pero no tiene registro
                fin_valida = isinstance(fin, datetime.date) or fin == NO_VENCE
                inicio_valido = isinstance(inicio, datetime.date) or inicio == VACIO
                if not (fin_valida and inicio_valido):
                    resultado.revisar.append((fila.nombre, curso.nombre, f'Inicio: {_mostrar(inicio)} · Terminación: {_mostrar(fin)}'))
                    continue
                datos = {
                    'funcionario': funcionario, 'curso': curso,
                    'fecha_inicio': inicio if isinstance(inicio, datetime.date) else None,
                    'fecha_terminacion': fin if isinstance(fin, datetime.date) else None,
                }
                if RegistroCurso.objects.filter(**datos).exclude(estado=RegistroCurso.Estado.RECHAZADO).exists():
                    resultado.registros_existentes += 1
                    continue
                RegistroCurso.objects.create(
                    **datos, estado=RegistroCurso.Estado.APROBADO, importado=True, registrado_por=usuario,
                )
                nuevos += 1
            resultado.registros_creados += nuevos
            resultado.encontrados.append((fila.nombre, funcionario, nuevos))
    return resultado


def _mostrar(valor):
    if isinstance(valor, datetime.date):
        return f'{valor:%d/%m/%Y}'
    return valor
