from django import forms
from django.core.exceptions import ValidationError

from funcionarios.models import Cargo

from .models import Curso, RegistroCurso


class CursoForm(forms.ModelForm):
    class Meta:
        model = Curso
        fields = ['nombre', 'cargos']
        widgets = {'cargos': forms.CheckboxSelectMultiple(attrs={'class': 'lista-casillas'})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if 'cargos' not in self.fields:
            return
        # Los cargos desactivados solo aparecen si el curso ya los tenía.
        cargos = Cargo.objects.filter(activo=True)
        if self.instance.pk:
            cargos = cargos | self.instance.cargos.all()
        self.fields['cargos'].queryset = cargos.distinct().order_by('nombre')

    def clean_nombre(self):
        nombre = ' '.join(self.cleaned_data['nombre'].split())
        repetidos = Curso.objects.filter(nombre__iexact=nombre)
        if self.instance.pk:
            repetidos = repetidos.exclude(pk=self.instance.pk)
        if repetidos.exists():
            raise ValidationError(f'Ya existe el curso «{nombre}».')
        return nombre


class NuevoCursoForm(CursoForm):
    """En la lista solo se escribe el nombre; los cargos se marcan después al editarlo."""

    class Meta(CursoForm.Meta):
        fields = ['nombre']


FECHA = forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d')


class RenovacionForm(forms.ModelForm):
    """Fechas de un curso que se volvió a hacer: deben vencer después de las que ya están registradas."""

    class Meta:
        model = RegistroCurso
        fields = ['fecha_inicio', 'fecha_terminacion']
        widgets = {'fecha_inicio': FECHA, 'fecha_terminacion': FECHA}
        help_texts = {
            'fecha_inicio': 'El día en que hizo el curso (la fecha del certificado).',
            'fecha_terminacion': 'Hasta cuándo es válido el certificado.',
        }

    def __init__(self, *args, vigente=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.vigente = vigente
        self.fields['fecha_inicio'].required = True
        self.fields['fecha_terminacion'].required = True

    def clean(self):
        datos = super().clean()
        inicio, fin = datos.get('fecha_inicio'), datos.get('fecha_terminacion')
        if inicio and fin and fin <= inicio:
            self.add_error('fecha_terminacion', 'Debe ser posterior a la fecha de inicio.')
        vigente = self.vigente
        if fin and vigente is not None and vigente.fecha_terminacion and fin <= vigente.fecha_terminacion:
            self.add_error(
                'fecha_terminacion',
                f'El curso que tiene registrado ya es válido hasta el {vigente.fecha_terminacion:%d/%m/%Y}. '
                'La renovación debe vencer después.',
            )
        return datos


class AmpliarForm(RenovacionForm):
    """El administrador amplía la fecha directamente con el certificado nuevo que le trae el funcionario."""

    class Meta(RenovacionForm.Meta):
        fields = ['fecha_inicio', 'fecha_terminacion', 'comentario']
        widgets = {**RenovacionForm.Meta.widgets, 'comentario': forms.Textarea(attrs={'rows': 2})}


class RevisionRenovacionForm(forms.ModelForm):
    """El administrador revisa la renovación que registró el funcionario: puede corregir las fechas y comentar."""

    class Meta:
        model = RegistroCurso
        fields = ['fecha_inicio', 'fecha_terminacion', 'comentario']
        widgets = {'fecha_inicio': FECHA, 'fecha_terminacion': FECHA, 'comentario': forms.Textarea(attrs={'rows': 2})}

    def __init__(self, *args, aprobando=True, **kwargs):
        super().__init__(*args, **kwargs)
        self.aprobando = aprobando
        self.fields['fecha_inicio'].required = aprobando
        self.fields['fecha_terminacion'].required = aprobando

    def clean(self):
        datos = super().clean()
        inicio, fin = datos.get('fecha_inicio'), datos.get('fecha_terminacion')
        if self.aprobando and inicio and fin and fin <= inicio:
            self.add_error('fecha_terminacion', 'Debe ser posterior a la fecha de inicio.')
        return datos
