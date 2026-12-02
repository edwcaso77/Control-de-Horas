from django.urls import path

from . import views

app_name = 'cursos'

urlpatterns = [
    path('', views.seguimiento, name='seguimiento'),
    path('descargar/excel/', views.seguimiento_excel, name='seguimiento_excel'),
    path('descargar/pdf/', views.seguimiento_pdf, name='seguimiento_pdf'),
    path('configurar/', views.lista, name='lista'),
    path('funcionario/<int:funcionario_id>/curso/<int:curso_id>/ampliar/', views.ampliar, name='ampliar'),
    path('renovacion/<int:pk>/revisar/', views.revisar, name='revisar'),
    path('mis-cursos/', views.mis_cursos, name='mis_cursos'),
    path('mis-cursos/<int:curso_id>/renovar/', views.renovar, name='renovar'),
    path('mis-cursos/renovacion/<int:pk>/cancelar/', views.cancelar_renovacion, name='cancelar_renovacion'),
    path('importar/', views.importar_excel, name='importar'),
    path('<int:pk>/editar/', views.editar, name='editar'),
    path('<int:pk>/estado/', views.cambiar_estado, name='estado'),
]
