from django import forms
from django.core.exceptions import ValidationError

from funcionarios.models import Funcionario

from .models import SolicitudHoraExtra

HORA = forms.TimeInput(attrs={'type': 'time'}, format='%H:%M')


class _HorarioForm(forms.ModelForm):
    # Si es False no se revisa que el tiempo se cruce con turnos u otras solicitudes (al rechazar no hace falta).
    validar_cruces = True

    def _funcionario_y_fecha(self, datos):
        return self.instance.funcionario, self.instance.fecha

    def clean(self):
        datos = super().clean()
        inicio, fin = datos.get('hora_inicio'), datos.get('hora_fin')
        if inicio and fin and inicio == fin:
            raise ValidationError('La hora de inicio y la de fin no pueden ser iguales.')
        if inicio and fin and self.validar_cruces:
            funcionario, fecha = self._funcionario_y_fecha(datos)
            if funcionario is not None and fecha is not None:
                cruce = SolicitudHoraExtra.buscar_cruce(funcionario, fecha, inicio, fin, excluir_pk=self.instance.pk)
                if cruce:
                    raise ValidationError(cruce)
        return datos


class SolicitudForm(_HorarioForm):
    """Lo que llena el funcionario. Elige de la lista el administrador que autoriza."""

    class Meta:
        model = SolicitudHoraExtra
        fields = ['hora_inicio', 'hora_fin', 'motivo', 'administrador']
        widgets = {
            'hora_inicio': HORA,
            'hora_fin': HORA,
            'motivo': forms.Textarea(attrs={'rows': 3}),
        }

    def __init__(self, *args, funcionario=None, fecha=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.funcionario = funcionario
        self.fecha = fecha
        administradores = Funcionario.objects.filter(es_administrador=True, usuario__is_active=True)
        if funcionario is not None:
            # Nadie se autoriza su propia hora extra.
            administradores = administradores.exclude(pk=funcionario.pk)
        campo = self.fields['administrador']
        campo.queryset = administradores
        campo.required = True
        campo.label = 'Administrador que autoriza'
        campo.empty_label = 'Seleccione…'
        campo.help_text = 'Solo este administrador verá y revisará la solicitud.'

    def _funcionario_y_fecha(self, datos):
        return self.funcionario, self.fecha


class SolicitudSinTurnoForm(SolicitudForm):
    """Hora extra en un día sin turno asignado (por ejemplo, un domingo que le pidieron trabajar)."""

    class Meta(SolicitudForm.Meta):
        fields = ['fecha'] + SolicitudForm.Meta.fields
        widgets = {**SolicitudForm.Meta.widgets, 'fecha': forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d')}

    def __init__(self, *args, hoy=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.hoy = hoy
        self.fields['fecha'].label = 'Día trabajado'
        if hoy:
            self.fields['fecha'].widget.attrs['max'] = hoy.isoformat()

    def clean_fecha(self):
        fecha = self.cleaned_data['fecha']
        if self.hoy and fecha > self.hoy:
            raise ValidationError('La hora extra se solicita después de trabajarla: ese día todavía no ha llegado.')
        return fecha

    def _funcionario_y_fecha(self, datos):
        return self.funcionario, datos.get('fecha')


class RevisionForm(_HorarioForm):
    """Lo que revisa el administrador: puede corregir el horario y dejar un comentario."""

    class Meta:
        model = SolicitudHoraExtra
        fields = ['hora_inicio', 'hora_fin', 'comentario']
        widgets = {
            'hora_inicio': HORA,
            'hora_fin': HORA,
            'comentario': forms.Textarea(attrs={'rows': 3}),
        }

    def __init__(self, *args, validar_cruces=True, **kwargs):
        super().__init__(*args, **kwargs)
        self.validar_cruces = validar_cruces
