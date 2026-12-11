"""Capa de aplicación: casos de uso.

RESPONSABILIDAD (capa: application)
Orquestar el dominio y el ledger para cumplir cada operación del sistema.

POO / SOLID
D: depende de las abstracciones del dominio (PaymentRepository, LedgerGateway), no
de la infraestructura.

EN LA ENTREVISTA
"Un caso de uso coordina (cargar, operar, guardar); las reglas siguen en el
dominio".
"""
