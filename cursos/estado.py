"""Estado de los cursos de cada funcionario y la alarma que le toca según la fecha de terminación.

- Faltan 2 meses (60 días) o menos: aviso en verde.
- Falta 1 mes (30 días) o menos: aviso en rojo.
- Faltan 15 días o menos: aviso en rojo, urgente.
- Ya pasó la fecha: vencido, en rojo.
Con más de 2 meses, o si el curso no se vence, no hay aviso.
"""
import datetime
from dataclasses import dataclass

from .models import Curso, RegistroCurso

DIAS_VERDE = 60
DIAS_ROJO = 30
DIAS_URGENTE = 15


class Nivel:
    VENCIDO = 'vencido'
    URGENTE = 'urgente'      # 15 días o menos
    ROJO = 'rojo'            # 30 días o menos
    VERDE = 'verde'          # 60 días o menos
    AL_DIA = 'al_dia'        # más de 60 días
    NO_VENCE = 'no_vence'
    SIN_REGISTRO = 'sin_registro'

    CON_AVISO = (VENCIDO, URGENTE, ROJO, VERDE)
    # Para ordenar: primero lo más grave.
    ORDEN = {VENCIDO: 0, URGENTE: 1, ROJO: 2, SIN_REGISTRO: 3, VERDE: 4, AL_DIA: 5, NO_VENCE: 6}


def nivel_por_dias(dias):
    if dias < 0:
        return Nivel.VENCIDO
    if dias <= DIAS_URGENTE:
        return Nivel.URGENTE
    if dias <= DIAS_ROJO:
        return Nivel.ROJO
    if dias <= DIAS_VERDE:
        return Nivel.VERDE
    return Nivel.AL_DIA


def _dias_texto(dias):
    return '1 día' if abs(dias) == 1 else f'{abs(dias)} días'


@dataclass
class EstadoCurso:
    curso: Curso
    vigente: RegistroCurso | None    # el aprobado que vence más tarde
    pendiente: RegistroCurso | None  # renovación que el administrador todavía no revisa
    requerido: bool                  # su cargo lo debe tener
    hoy: datetime.date
    funcionario: object = None
    rechazado: RegistroCurso | None = None  # la última renovación, si el administrador la rechazó

    @property
    def dias(self):
        """Días que faltan para que se venza (negativo si ya se venció). None si no tiene fecha."""
        if self.vigente is None or self.vigente.fecha_terminacion is None:
            return None
        return (self.vigente.fecha_terminacion - self.hoy).days

    @property
    def nivel(self):
        if self.vigente is None:
            return Nivel.SIN_REGISTRO
        if self.vigente.fecha_terminacion is None:
            return Nivel.NO_VENCE
        return nivel_por_dias(self.dias)

    @property
    def con_aviso(self):
        return self.requerido and self.nivel in Nivel.CON_AVISO

    @property
    def color(self):
        """Color del aviso: rojo, verde o neutro."""
        return {Nivel.VENCIDO: 'rojo', Nivel.URGENTE: 'rojo', Nivel.ROJO: 'rojo', Nivel.VERDE: 'verde'}.get(self.nivel, 'neutro')

    @property
    def texto(self):
        nivel, dias = self.nivel, self.dias
        if nivel == Nivel.SIN_REGISTRO:
            return 'Sin registro'
        if nivel == Nivel.NO_VENCE:
            return 'No se vence'
        if nivel == Nivel.VENCIDO:
            return f'Vencido hace {_dias_texto(dias)}'
        if dias == 0:
            return 'Vence hoy'
        if nivel == Nivel.AL_DIA:
            return 'Al día'
        return f'Vence en {_dias_texto(dias)}'

    @property
    def orden(self):
        return (Nivel.ORDEN[self.nivel], self.dias if self.dias is not None else 0, self.curso.nombre)


def _mas_reciente(actual, nuevo):
    """El registro que vence más tarde; el que no vence gana a todos."""
    if actual is None:
        return nuevo
    if actual.fecha_terminacion is None:
        return actual
    if nuevo.fecha_terminacion is None or nuevo.fecha_terminacion > actual.fecha_terminacion:
        return nuevo
    return actual


def estados_por_funcionario(funcionarios, hoy):
    """{funcionario.pk: [EstadoCurso, …]} con los cursos que le exige su cargo y los que tenga registrados,
    ordenados de lo más grave a lo menos grave. Hace pocas consultas aunque sean muchos funcionarios."""
    funcionarios = list(funcionarios)
    cursos = list(Curso.objects.filter(activo=True).prefetch_related('cargos'))
    cargos_por_curso = {curso.pk: {cargo.pk for cargo in curso.cargos.all()} for curso in cursos}

    vigentes, pendientes, ultimos = {}, {}, {}
    registros = RegistroCurso.objects.filter(
        funcionario__in=funcionarios, curso__activo=True,
    ).select_related('revisado_por').order_by('creado', 'pk')
    for registro in registros:
        clave = (registro.funcionario_id, registro.curso_id)
        ultimos[clave] = registro
        if registro.estado == RegistroCurso.Estado.APROBADO:
            vigentes[clave] = _mas_reciente(vigentes.get(clave), registro)
        elif registro.estado == RegistroCurso.Estado.PENDIENTE:
            pendientes[clave] = registro

    resultado = {}
    for funcionario in funcionarios:
        estados = []
        for curso in cursos:
            clave = (funcionario.pk, curso.pk)
            requerido = funcionario.cargo_id is not None and funcionario.cargo_id in cargos_por_curso[curso.pk]
            if requerido or clave in vigentes or clave in pendientes:
                ultimo = ultimos.get(clave)
                rechazado = ultimo if ultimo is not None and ultimo.estado == RegistroCurso.Estado.RECHAZADO else None
                estados.append(EstadoCurso(
                    curso, vigentes.get(clave), pendientes.get(clave), requerido, hoy, funcionario, rechazado,
                ))
        resultado[funcionario.pk] = sorted(estados, key=lambda e: e.orden)
    return resultado


def estados_de(funcionario, hoy):
    return estados_por_funcionario([funcionario], hoy)[funcionario.pk]


def avisos_de(funcionario, hoy):
    """Los cursos por los que hay que avisarle (vencidos o que se vencen en 60 días o menos)."""
    return [estado for estado in estados_de(funcionario, hoy) if estado.con_aviso]


class Resumen:
    """Estado general de cada funcionario, como en el Excel: lo más grave que tenga entre los cursos de su cargo."""
    VENCIDO = 'vencido'
    POR_VENCER = 'por_vencer'
    SIN_REGISTRO = 'sin_registro'
    AL_DIA = 'al_dia'

    TEXTOS = {VENCIDO: 'Con algún curso vencido', POR_VENCER: 'Con algún curso por vencer',
              SIN_REGISTRO: 'Con cursos sin registro', AL_DIA: 'Al día'}


def resumen_de(estados):
    """Estado general a partir de los EstadoCurso de un funcionario (solo los que pide su cargo).
    None si su cargo no pide ningún curso."""
    niveles = {e.nivel for e in estados if e.requerido}
    if not niveles:
        return None
    if Nivel.VENCIDO in niveles:
        return Resumen.VENCIDO
    if niveles & {Nivel.URGENTE, Nivel.ROJO, Nivel.VERDE}:
        return Resumen.POR_VENCER
    if Nivel.SIN_REGISTRO in niveles:
        return Resumen.SIN_REGISTRO
    return Resumen.AL_DIA
