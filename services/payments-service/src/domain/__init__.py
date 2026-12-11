"""Capa de dominio: entidades, value objects, excepciones y contratos.

RESPONSABILIDAD (capa: domain)
Reglas de negocio de un pago en Python puro, sin imports de frameworks.

POO / SOLID
D: aquí se declaran las abstracciones (repositories.py) que la infraestructura
implementa: PaymentRepository y LedgerGateway.

EN LA ENTREVISTA
"Es el centro de la arquitectura: se testea sin base de datos ni servidor web y es
lo que menos debería cambiar al cambiar de tecnología".
"""
