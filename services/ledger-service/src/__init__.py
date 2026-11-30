"""Paquete raíz del código de ledger-service.

RESPONSABILIDAD (estructura)
Agrupa las cuatro capas de la arquitectura limpia. Las dependencias apuntan hacia
adentro:
    api -> application -> domain <- infrastructure
Excepción deliberada: api/main.py conoce todas las capas porque las conecta.

POO / SOLID
No define clases. La separación en paquetes es la base de S (responsabilidad
única por capa) y de D (el dominio no depende de detalles técnicos).

EN LA ENTREVISTA
"La regla clave es la dirección de las dependencias: el dominio no importa
FastAPI ni SQLAlchemy, así puedo cambiarlos sin tocar las reglas de negocio".
"""
