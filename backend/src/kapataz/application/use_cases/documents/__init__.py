"""Casos de uso de la ingesta que usa la API: subir, listar, revisar, corregir y aprobar.

RF-IN-01 a RF-IN-09, RN-08 y RN-10. Toda escritura pasa por ``SourceDocument``
y la pide el usuario desde la pantalla de revisión: aquí no escribe ningún
agente. Cada caso de uso es una transacción con la cuenta de la sesión fijada,
y un documento de otra cuenta se comporta como uno que no existe.
"""
