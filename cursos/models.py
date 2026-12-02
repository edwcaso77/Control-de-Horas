from django.conf import settings
from django.db import models

from funcionarios.models import Cargo, Funcionario


class Curso(models.Model):
    """Curso de formación continua que deben tener vigente los funcionarios de ciertos cargos."""

    nombre = models.CharField('nombre', max_length=150, unique=True)
    cargos = models.ManyToManyField(
        Cargo, blank=True, related_name='cursos', verbose_name='cargos que lo deben tener',
        help_text='A los funcionarios de estos cargos se les hace seguimiento y se les avisa antes de que se venza.',
    )
    activo = models.BooleanField('activo', default=True)

    class Meta:
        ordering = ['nombre']
        verbose_name = 'curso'
        verbose_name_plural = 'cursos'

    def __str__(self):
        return self.nombre


class RegistroCurso(models.Model):
    """Una vez que el funcionario hizo el curso: desde cuándo y hasta cuándo es válido.
    Cada renovación es un registro nuevo; el vigente es el aprobado que vence más tarde."""

    class Estado(models.TextChoices):
        PENDIENTE = 'pendiente', 'Pendiente'
        APROBADO = 'aprobado', 'Aprobado'
        RECHAZADO = 'rechazado', 'Rechazado'

    funcionario = models.ForeignKey(
        Funcionario, on_delete=models.PROTECT, related_name='registros_curso', verbose_name='funcionario',
    )
    curso = models.ForeignKey(Curso, on_delete=models.PROTECT, related_name='registros', verbose_name='curso')
    fecha_inicio = models.DateField('fecha de inicio', null=True, blank=True)
    fecha_terminacion = models.DateField(
        'fecha de terminación', null=True, blank=True,
        help_text='Hasta cuándo es válido el curso. Vacía: no se vence.',
    )
    estado = models.CharField('estado', max_length=10, choices=Estado.choices, default=Estado.PENDIENTE)
    comentario = models.TextField('comentario del administrador', max_length=500, blank=True)
    registrado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='+', verbose_name='registrado por',
    )
    revisado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='+', verbose_name='revisado por',
    )
    revisado_en = models.DateTimeField('revisado en', null=True, blank=True)
    importado = models.BooleanField('importado del Excel', default=False)
    creado = models.DateTimeField('registrado en', auto_now_add=True)

    class Meta:
        ordering = ['funcionario', 'curso', '-fecha_terminacion']
        verbose_name = 'registro de curso'
        verbose_name_plural = 'registros de cursos'

    def __str__(self):
        hasta = f'{self.fecha_terminacion:%d/%m/%Y}' if self.fecha_terminacion else 'no vence'
        return f'{self.funcionario} · {self.curso} · hasta {hasta}'
