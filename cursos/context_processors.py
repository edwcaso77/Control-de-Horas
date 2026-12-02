from django.utils import timezone

from .estado import avisos_de


def avisos_cursos(request):
    """Cursos vencidos o por vencer del funcionario que entró, para el aviso de arriba en todas las páginas."""
    funcionario = getattr(request.user, 'funcionario', None) if request.user.is_authenticated else None
    if funcionario is None:
        return {}
    avisos = avisos_de(funcionario, timezone.localdate())
    if not avisos:
        return {}
    return {
        'avisos_cursos': avisos,
        'aviso_cursos_color': 'rojo' if any(a.color == 'rojo' for a in avisos) else 'verde',
    }


def renovaciones_pendientes(request):
    """Renovaciones de cursos que los funcionarios registraron y faltan por revisar, para el contador del menú."""
    from funcionarios.permisos import es_administrador

    from .models import RegistroCurso

    if not es_administrador(request.user):
        return {}
    pendientes = RegistroCurso.objects.filter(
        estado=RegistroCurso.Estado.PENDIENTE, curso__activo=True, funcionario__usuario__is_active=True,
    ).count()
    return {'renovaciones_pendientes': pendientes}
