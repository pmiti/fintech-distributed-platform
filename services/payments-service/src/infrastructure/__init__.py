"""Capa de infraestructura: adaptadores que implementan los contratos del dominio.

RESPONSABILIDAD (capa: infrastructure)
Detalles técnicos. En la etapa 1 solo hay implementaciones en memoria (fakes); la
base de datos y el cliente HTTP del ledger llegarán en etapas siguientes.

POO / SOLID
D: esta capa depende del dominio, nunca al revés.

EN LA ENTREVISTA
"Son adaptadores: se pueden reemplazar sin reescribir las reglas de negocio".
"""
