"""Gama de colores de los turnos: el color dice en qué jornada se trabaja y cada turno lleva un tono distinto.

Mañana, azules · Tarde, naranjas y amarillos · Tarde-noche, morados · Partida o todo el día, verdes ·
Horas variables o sin horario, grises.
"""
import datetime

MANANA, TARDE, NOCHE, DIA, VARIABLE = 'Mañana', 'Tarde', 'Tarde-noche', 'Partida o todo el día', 'Horas variables'

# Los primeros tonos son los más distintos entre sí, y sobre todos se lee bien la abreviatura.
TONOS = {
    MANANA: [
        '#0770B8', '#0D3BF2', '#BEE4E9', '#1BC8F3', '#1D38A5', '#ADBCFB', '#0B4F6C', '#087E9B', '#2A60F4', '#25436F',
        '#0C71E4', '#8199F8', '#183F8B', '#85B6D6', '#55ABF6', '#0A2DB8', '#81E8F8', '#57B8C7', '#C9D1ED', '#576DC7',
        '#2D6286',
    ],
    TARDE: [
        '#FFAE00', '#AE2C04', '#F4DBC2', '#FB996F', '#E4CF67', '#F98124', '#9F6604', '#712A14', '#FAD933', '#E9BC81',
        '#FBB151', '#6B4E00',
    ],
    NOCHE: [
        '#6A3FB5', '#E8CFE0', '#BF20DF', '#ED7ECB', '#9C1674', '#A691CA', '#6620DF', '#D21EB4', '#5F448D', '#43186B',
    ],
    DIA: ['#2E7D32', '#C4E3D8', '#53D22D', '#B5E585', '#264F40', '#2DD296', '#68B699'],
    VARIABLE: ['#5D6D7E', '#D8DCDE', '#98A4B3'],
}

# Primero los que más se programan juntos (enfermería y médicos), para que reciban los tonos más distintos.
PRIORIDAD = [
    'C1', 'C2', 'M1', 'C3', 'M2', 'M3', 'T1', 'T2', 'T3', 'X1', 'X2', 'X3', 'A', 'E', 'HC',
    'M4', 'NM', 'C4', 'AC', 'T4', 'NT', 'X4', 'N4', 'H', 'M', 'T', 'N', 'A1', 'A2', 'A3', 'GA', 'GA1', 'GA2',
]


def jornada(tipo):
    """Jornada de un tipo de turno según su horario."""
    if not tipo.bloques:
        return VARIABLE
    inicio, fin = tipo.bloques[0][0], tipo.hora_fin_ultimo_bloque
    cruza = fin <= inicio  # termina a medianoche o al día siguiente
    if not cruza and fin <= datetime.time(15):
        return MANANA
    if tipo.tiene_segundo_bloque or inicio < datetime.time(10):
        return NOCHE if cruza and not tipo.tiene_segundo_bloque else DIA
    return NOCHE if cruza or fin > datetime.time(20) else TARDE


def repartir(tipos):
    """{tipo: color} con la gama de su jornada. Si una gama se agota, sus tonos se repiten desde el primero."""
    lugar = {codigo: i for i, codigo in enumerate(PRIORIDAD)}
    usados = dict.fromkeys(TONOS, 0)
    colores = {}
    for tipo in sorted(tipos, key=lambda t: (lugar.get(t.abreviatura.upper(), len(lugar)), t.abreviatura)):
        gama = jornada(tipo)
        colores[tipo] = TONOS[gama][usados[gama] % len(TONOS[gama])]
        usados[gama] += 1
    return colores
