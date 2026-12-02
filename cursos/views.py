from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Count, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.http import HttpResponse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.text import slugify
from django.views.decorators.http import require_POST

from funcionarios.models import Area, Cargo, Funcionario
from funcionarios.permisos import administrador_requerido

from . import descargas, importar
from .estado import (
    DIAS_ROJO, DIAS_URGENTE, DIAS_VERDE, Nivel, Resumen, estados_de, estados_por_funcionario, resumen_de,
)
from .forms import AmpliarForm, CursoForm, NuevoCursoForm, RenovacionForm, RevisionRenovacionForm
from .models import Curso, RegistroCurso

TAMANO_MAXIMO = 10 * 1024 * 1024


@administrador_requerido
def lista(request):
    """Los cursos de formación continua y los cargos que los deben tener."""
    form = NuevoCursoForm(request.POST or None)
    if form.is_valid():
        curso = form.save()
        messages.success(request, f'Curso «{curso}» agregado. Marque los cargos que lo deben tener.')
        return redirect('cursos:editar', pk=curso.pk)
    cursos = Curso.objects.prefetch_related('cargos').annotate(
        registros_aprobados=Count('registros', filter=Q(registros__estado=RegistroCurso.Estado.APROBADO)),
    )
    return render(request, 'cursos/lista.html', {'cursos': cursos, 'form': form})


@administrador_requerido
def editar(request, pk):
    curso = get_object_or_404(Curso, pk=pk)
    form = CursoForm(request.POST or None, instance=curso)
    if form.is_valid():
        form.save()
        messages.success(request, f'Curso «{curso}» actualizado.')
        return redirect('cursos:lista')
    return render(request, 'cursos/editar.html', {'form': form, 'curso': curso})


@require_POST
@administrador_requerido
def cambiar_estado(request, pk):
    curso = get_object_or_404(Curso, pk=pk)
    curso.activo = not curso.activo
    curso.save(update_fields=['activo'])
    messages.success(request, f'Curso «{curso}» {"activado" if curso.activo else "desactivado"}.')
    return redirect('cursos:lista')


@administrador_requerido
def importar_excel(request):
    """Sube el Excel de gestión humana y carga la hoja «SEGUIMIENTO DE CURSOS»."""
    contexto = {'hoja': importar.HOJA}
    if request.method == 'POST':
        archivo = request.FILES.get('archivo')
        if archivo is None:
            contexto['error_archivo'] = 'Elija el archivo de Excel.'
        elif not archivo.name.lower().endswith('.xlsx'):
            contexto['error_archivo'] = 'El archivo debe ser de Excel (.xlsx).'
        elif archivo.size > TAMANO_MAXIMO:
            contexto['error_archivo'] = 'El archivo es demasiado grande (máximo 10 MB).'
        else:
            try:
                resultado = importar.importar(archivo, usuario=request.user)
            except importar.ErrorDeArchivo as error:
                contexto['error_archivo'] = str(error)
            else:
                return render(request, 'cursos/importar_resultado.html', {'r': resultado})
    return render(request, 'cursos/importar.html', contexto)


def _funcionario(request):
    funcionario = getattr(request.user, 'funcionario', None)
    if funcionario is None:
        raise Http404
    return funcionario


@login_required
def mis_cursos(request):
    """Los cursos del funcionario con su vencimiento y el aviso que le toca."""
    funcionario = _funcionario(request)
    return render(request, 'cursos/mis_cursos.html', {
        'estados': estados_de(funcionario, timezone.localdate()),
        'funcionario': funcionario,
        'dias_verde': DIAS_VERDE, 'dias_rojo': DIAS_ROJO, 'dias_urgente': DIAS_URGENTE,
    })


@login_required
def renovar(request, curso_id):
    """El funcionario registra las fechas del curso que volvió a hacer. Queda pendiente hasta que el administrador
    lo apruebe; mientras tanto sigue valiendo el anterior."""
    funcionario = _funcionario(request)
    estado = next((e for e in estados_de(funcionario, timezone.localdate()) if e.curso.pk == curso_id), None)
    if estado is None:
        raise Http404
    if estado.pendiente:
        messages.error(request, f'Ya registró una renovación de «{estado.curso}» que está en revisión.')
        return redirect('cursos:mis_cursos')
    form = RenovacionForm(request.POST or None, vigente=estado.vigente)
    if form.is_valid():
        registro = form.save(commit=False)
        registro.funcionario = funcionario
        registro.curso = estado.curso
        registro.estado = RegistroCurso.Estado.PENDIENTE
        registro.registrado_por = request.user
        registro.save()
        messages.success(request, f'Renovación de «{estado.curso}» enviada. El administrador la revisará con el certificado.')
        return redirect('cursos:mis_cursos')
    return render(request, 'cursos/renovar.html', {'form': form, 'estado': estado})


@require_POST
@login_required
def cancelar_renovacion(request, pk):
    """El funcionario cancela una renovación suya que todavía no se ha revisado."""
    registro = get_object_or_404(RegistroCurso, pk=pk, funcionario__usuario=request.user)
    if registro.estado != RegistroCurso.Estado.PENDIENTE:
        messages.error(request, 'Esa renovación ya fue revisada y no se puede cancelar.')
    else:
        registro.delete()
        messages.success(request, f'Renovación de «{registro.curso}» cancelada.')
    return redirect('cursos:mis_cursos')


# Pestañas del seguimiento: qué cursos se listan.
PESTANAS = [
    ('aviso', 'Vencidos y por vencer'),
    ('pendientes', 'Renovaciones por revisar'),
    ('sin_registro', 'Sin registro'),
    ('todos', 'Todos'),
]


def _en_pestana(estado, pestana):
    if pestana == 'pendientes':
        return estado.pendiente is not None
    if not estado.requerido:
        return False
    if pestana == 'aviso':
        return estado.nivel in Nivel.CON_AVISO
    if pestana == 'sin_registro':
        return estado.nivel == Nivel.SIN_REGISTRO
    return True


def funcionarios_activos(hoy):
    """Funcionarios que pueden entrar y no se han retirado."""
    return Funcionario.objects.filter(usuario__is_active=True).filter(
        Q(fecha_retiro__isnull=True) | Q(fecha_retiro__gte=hoy),
    ).select_related('cargo', 'area')


def seguimiento_filtrado(request, hoy):
    """Lo que comparten la página de seguimiento y sus descargas: filtros, filas y resumen."""
    funcionarios = funcionarios_activos(hoy)
    area = request.GET.get('area', '')
    area = Area.objects.filter(pk=area).first() if area.isdigit() else None
    cargo = request.GET.get('cargo', '')
    cargo = Cargo.objects.filter(pk=cargo).first() if cargo.isdigit() else None
    busqueda = request.GET.get('q', '').strip()
    if area:
        funcionarios = funcionarios.filter(area=area)
    if cargo:
        funcionarios = funcionarios.filter(cargo=cargo)
    if busqueda:
        funcionarios = funcionarios.filter(Q(nombres__icontains=busqueda) | Q(apellidos__icontains=busqueda)
                                           | Q(numero_documento__icontains=busqueda))
    pestana = request.GET.get('ver', 'aviso')
    if pestana not in dict(PESTANAS):
        pestana = 'aviso'

    funcionarios = list(funcionarios)
    estados = estados_por_funcionario(funcionarios, hoy)
    resumen = {clave: 0 for clave in Resumen.TEXTOS}
    filas, pendientes, por_funcionario = [], 0, []
    for funcionario in funcionarios:
        general = resumen_de(estados[funcionario.pk])
        if general:
            resumen[general] += 1
            por_funcionario.append((funcionario, estados[funcionario.pk], general))
        for estado in estados[funcionario.pk]:
            pendientes += estado.pendiente is not None
            if _en_pestana(estado, pestana):
                filas.append(estado)
    filas.sort(key=lambda e: (e.orden, e.funcionario.apellidos, e.funcionario.nombres))
    filtros = {clave: valor for clave, valor in (
        ('area', area.pk if area else ''), ('cargo', cargo.pk if cargo else ''), ('q', busqueda),
    ) if valor}
    return {
        'filas': filas, 'pestana': pestana, 'pestanas': PESTANAS, 'pendientes': pendientes,
        'resumen': [(clave, Resumen.TEXTOS[clave], resumen[clave]) for clave in Resumen.TEXTOS],
        'areas': Area.objects.filter(activo=True), 'area': area,
        'cargos': Cargo.objects.filter(activo=True), 'cargo': cargo,
        'busqueda': busqueda, 'filtros': urlencode(filtros), 'hoy': hoy,
        'por_funcionario': por_funcionario,
        'descripcion_filtros': ' · '.join(texto for texto in (
            str(area) if area else '', str(cargo) if cargo else '', f'«{busqueda}»' if busqueda else '',
        ) if texto),
        'nombre_archivo': '_'.join(['seguimiento_cursos', f'{hoy:%Y-%m-%d}', pestana]
                                   + [slugify(str(valor)) for valor in (area, cargo) if valor]),
    }


@administrador_requerido
def seguimiento(request):
    """Los cursos de todos los funcionarios: vencidos, por vencer, sin registro y renovaciones por revisar."""
    contexto = seguimiento_filtrado(request, timezone.localdate())
    contexto['dias_verde'] = DIAS_VERDE
    return render(request, 'cursos/seguimiento.html', contexto)


def _descarga(contenido, tipo, nombre):
    respuesta = HttpResponse(contenido, content_type=tipo)
    respuesta['Content-Disposition'] = f'attachment; filename="{nombre}"'
    return respuesta


@administrador_requerido
def seguimiento_excel(request):
    """El seguimiento en Excel con los filtros de la página: la lista de la pestaña y una hoja por funcionario."""
    contexto = seguimiento_filtrado(request, timezone.localdate())
    return _descarga(descargas.seguimiento_excel(contexto),
                     'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                     f"{contexto['nombre_archivo']}.xlsx")


@administrador_requerido
def seguimiento_pdf(request):
    """El seguimiento en PDF con los filtros de la página, para imprimir."""
    contexto = seguimiento_filtrado(request, timezone.localdate())
    return _descarga(descargas.seguimiento_pdf(contexto), 'application/pdf', f"{contexto['nombre_archivo']}.pdf")


def _siguiente(request):
    """La página del seguimiento de donde vino (con sus filtros), solo si es de este mismo sitio."""
    siguiente = request.POST.get('siguiente') or request.GET.get('siguiente', '')
    if siguiente and url_has_allowed_host_and_scheme(siguiente, allowed_hosts={request.get_host()}):
        return siguiente
    return ''


def _volver(request):
    return redirect(_siguiente(request) or 'cursos:seguimiento')


def _contexto_volver(request):
    siguiente = _siguiente(request)
    return {'siguiente': siguiente, 'volver': siguiente or reverse('cursos:seguimiento')}


@administrador_requerido
def ampliar(request, funcionario_id, curso_id):
    """El administrador registra el curso renovado con el certificado que le trae el funcionario."""
    funcionario = get_object_or_404(Funcionario.objects.select_related('cargo', 'area'), pk=funcionario_id)
    curso = get_object_or_404(Curso, pk=curso_id, activo=True)
    estado = next((e for e in estados_de(funcionario, timezone.localdate()) if e.curso == curso), None)
    if estado is not None and estado.pendiente:
        # Ya registró una renovación: se revisa esa en lugar de crear otra.
        return redirect(f"{reverse('cursos:revisar', args=[estado.pendiente.pk])}?{request.GET.urlencode()}")
    form = AmpliarForm(request.POST or None, vigente=estado.vigente if estado else None)
    if form.is_valid():
        registro = form.save(commit=False)
        registro.funcionario = funcionario
        registro.curso = curso
        registro.estado = RegistroCurso.Estado.APROBADO
        registro.registrado_por = request.user
        registro.revisado_por = request.user
        registro.revisado_en = timezone.now()
        registro.save()
        messages.success(request, f'«{curso}» de {funcionario} queda válido hasta el {registro.fecha_terminacion:%d/%m/%Y}.')
        return _volver(request)
    return render(request, 'cursos/ampliar.html', {
        'form': form, 'funcionario': funcionario, 'curso': curso, 'estado': estado, **_contexto_volver(request),
    })


@administrador_requerido
def revisar(request, pk):
    """El administrador aprueba (corrigiendo las fechas si hace falta) o rechaza la renovación del funcionario."""
    registro = get_object_or_404(
        RegistroCurso.objects.select_related('funcionario__cargo', 'funcionario__area', 'curso'),
        pk=pk, estado=RegistroCurso.Estado.PENDIENTE,
    )
    decision = request.POST.get('decision')
    if request.method == 'POST' and decision not in (RegistroCurso.Estado.APROBADO, RegistroCurso.Estado.RECHAZADO):
        raise Http404
    estado = next((e for e in estados_de(registro.funcionario, timezone.localdate()) if e.curso == registro.curso), None)
    form = RevisionRenovacionForm(
        request.POST or None, instance=registro, aprobando=decision != RegistroCurso.Estado.RECHAZADO,
    )
    if request.method == 'POST' and form.is_valid():
        comentario = form.cleaned_data['comentario']
        if decision == RegistroCurso.Estado.RECHAZADO:
            # Al rechazar solo se guarda el comentario; las fechas quedan como las escribió el funcionario.
            registro.refresh_from_db()
            registro.comentario = comentario
        else:
            registro = form.save(commit=False)
        registro.estado = decision
        registro.revisado_por = request.user
        registro.revisado_en = timezone.now()
        registro.save()
        if decision == RegistroCurso.Estado.APROBADO:
            messages.success(request, f'Renovación aprobada: «{registro.curso}» de {registro.funcionario} '
                                      f'queda válido hasta el {registro.fecha_terminacion:%d/%m/%Y}.')
        else:
            messages.success(request, f'Renovación de «{registro.curso}» de {registro.funcionario} rechazada.')
        return _volver(request)
    return render(request, 'cursos/revisar.html', {
        'form': form, 'registro': registro, 'estado': estado, **_contexto_volver(request),
    })
