from django.core.management.base import BaseCommand
from django.db import transaction

from turnos.colores import jornada, repartir
from turnos.models import TipoTurno


class Command(BaseCommand):
    help = 'Asigna a todos los tipos de turno la gama de colores según su jornada. Reemplaza los colores actuales.'

    def add_arguments(self, parser):
        parser.add_argument('--aplicar', action='store_true', help='Guarda los cambios. Sin esta opción solo los muestra.')

    @transaction.atomic
    def handle(self, *args, aplicar, **opciones):
        for tipo, color in repartir(TipoTurno.objects.all()).items():
            self.stdout.write(f'{jornada(tipo):22} {tipo.abreviatura:5} {tipo.color} -> {color}')
            if aplicar:
                TipoTurno.objects.filter(pk=tipo.pk).update(color=color)
        self.stdout.write('Colores guardados.' if aplicar else 'No se guardó nada. Use --aplicar para guardar.')
