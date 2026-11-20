import datetime

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from funcionarios.permisos import administrador_requerido
from turnos.models import AsignacionTurno

from .forms import RevisionForm, SolicitudForm, SolicitudSinTurnoForm
from .models import SolicitudHoraExtra


def _volver_al_dia(fecha):
    return redirect('calendario:dia', anio=fecha.year, mes=fecha.month, dia=fecha.day)


def _solicitudes_del_dia(funcionario, fecha):
    """Lo que el funcionario ya pidió ese día, para mostrarlo en el formulario y no repetirlo."""
    return SolicitudHoraExtra.objects.filter(funcionario=funcionario, fecha=fecha).order_by('hora_inicio')


@login_required
def solicitar(request, turno_id):
    """El funcionario solicita hora extra sobre uno de sus turnos ya trabajados (hoy o días anteriores).
    Puede hacer varias solicitudes del mismo turno (lo llaman más de una vez), siempre que el tiempo no se cruce."""
    turno = get_object_or_404(
        AsignacionTurno.objects.select_related('tipo_turno', 'funcionario'),
        pk=turno_id, funcionario__usuario=request.user,
    )
    if turno.fecha > timezone.localdate():
        messages.error(request, 'La hora extra se solicita después de trabajarla: este día todavía no ha llegado.')
        return _volver_al_dia(turno.fecha)

    # Se propone que la hora extra empiece cuando termina el turno.
    fin_turno = turno.hora_fin or turno.tipo_turno.hora_fin_ultimo_bloque
    form = SolicitudForm(
        request.POST or None, initial={'hora_inicio': fin_turno}, funcionario=turno.funcionario, fecha=turno.fecha,
    )
    if form.is_valid():
        solicitud = form.save(commit=False)
        solicitud.funcionario = turno.funcionario
        solicitud.fecha = turno.fecha
        solicitud.turno = turno
        solicitud.save()
        messages.success(request, f'Solicitud de hora extra enviada ({solicitud.horas_texto}). El administrador la revisará.')
        return _volver_al_dia(turno.fecha)
    return render(request, 'horas_extra/solicitar.html', {
        'form': form, 'turno': turno, 'fecha': turno.fecha, 'del_dia': _solicitudes_del_dia(turno.funcionario, turno.fecha),
    })


@login_required
def solicitar_sin_turno(request):
    """El funcionario solicita hora extra fuera de turno (ej.: lo llamaron a trabajar un domingo, o lo llamaron
    otra vez después de salir). Puede hacer varias el mismo día, siempre que el tiempo no se cruce."""
    funcionario = getattr(request.user, 'funcionario', None)
    if funcionario is None:
        raise Http404
    hoy = timezone.localdate()
    try:
        inicial = datetime.date.fromisoformat(request.GET.get('fecha', ''))
    except ValueError:
        inicial = hoy
    fecha = min(inicial, hoy)
    form = SolicitudSinTurnoForm(request.POST or None, initial={'fecha': fecha}, funcionario=funcionario, hoy=hoy)
    if form.is_valid():
        solicitud = form.save(commit=False)
        solicitud.funcionario = funcionario
        solicitud.save()
        messages.success(request, f'Solicitud de hora extra enviada ({solicitud.horas_texto}). El administrador la revisará.')
        return _volver_al_dia(solicitud.fecha)
    if form.is_bound and form.cleaned_data.get('fecha'):
        fecha = form.cleaned_data['fecha']
    return render(request, 'horas_extra/solicitar.html', {
        'form': form, 'turno': None, 'fecha': fecha, 'del_dia': _solicitudes_del_dia(funcionario, fecha),
    })


@require_POST
@login_required
def cancelar(request, pk):
    """El funcionario cancela una solicitud suya que todavía no se ha revisado."""
    solicitud = get_object_or_404(SolicitudHoraExtra, pk=pk, funcionario__usuario=request.user)
    if not solicitud.pendiente:
        messages.error(request, 'Esa solicitud ya fue revisada y no se puede cancelar.')
    else:
        solicitud.delete()
        messages.success(request, 'Solicitud cancelada.')
    return _volver_al_dia(solicitud.fecha)


ESTADOS_FILTRO = {
    'pendientes': SolicitudHoraExtra.Estado.PENDIENTE,
    'aprobadas': SolicitudHoraExtra.Estado.APROBADA,
    'rechazadas': SolicitudHoraExtra.Estado.RECHAZADA,
}


@administrador_requerido
def lista(request):
    estado = request.GET.get('estado', 'pendientes')
    solicitudes = SolicitudHoraExtra.visibles_para(request.user).select_related(
        'funcionario__cargo', 'funcionario__area', 'turno__tipo_turno', 'revisado_por', 'administrador',
    )
    if estado in ESTADOS_FILTRO:
        solicitudes = solicitudes.filter(estado=ESTADOS_FILTRO[estado])
    else:
        estado = 'todas'
    return render(request, 'horas_extra/lista.html', {'solicitudes': solicitudes, 'estado': estado})


@administrador_requerido
def revisar(request, pk):
    """El administrador corrige el horario si hace falta, comenta y aprueba o rechaza."""
    # Cada administrador solo abre las solicitudes dirigidas a él (y las antiguas sin administrador).
    solicitud = get_object_or_404(
        SolicitudHoraExtra.visibles_para(request.user)
        .select_related('funcionario__cargo', 'funcionario__area', 'turno__tipo_turno', 'administrador'),
        pk=pk,
    )
    decision = request.POST.get('decision')
    if request.method == 'POST' and decision not in (SolicitudHoraExtra.Estado.APROBADA, SolicitudHoraExtra.Estado.RECHAZADA):
        raise Http404
    # Al rechazar no importa si el tiempo se cruza con otra solicitud o con el turno.
    form = RevisionForm(
        request.POST or None, instance=solicitud, validar_cruces=decision != SolicitudHoraExtra.Estado.RECHAZADA,
    )
    if request.method == 'POST':
        if form.is_valid():
            solicitud = form.save(commit=False)
            solicitud.estado = decision
            solicitud.revisado_por = request.user
            solicitud.revisado_en = timezone.now()
            solicitud.save()
            messages.success(
                request, f'Hora extra de {solicitud.funcionario} {solicitud.get_estado_display().lower()} ({solicitud.horas_texto}).',
            )
            return redirect('horas_extra:lista')
    return render(request, 'horas_extra/revisar.html', {'form': form, 'solicitud': solicitud})
