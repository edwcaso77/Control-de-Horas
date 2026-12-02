from django.contrib import admin

from .models import Curso, RegistroCurso


@admin.register(Curso)
class CursoAdmin(admin.ModelAdmin):
    list_display = ['nombre', 'activo']
    filter_horizontal = ['cargos']


@admin.register(RegistroCurso)
class RegistroCursoAdmin(admin.ModelAdmin):
    list_display = ['funcionario', 'curso', 'fecha_inicio', 'fecha_terminacion', 'estado']
    list_filter = ['estado', 'curso']
    search_fields = ['funcionario__nombres', 'funcionario__apellidos', 'funcionario__numero_documento']
