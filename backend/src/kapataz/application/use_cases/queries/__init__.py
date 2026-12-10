"""Casos de uso de lectura de las herramientas del agente (plan §4.6, RF-CO-04).

Uno por herramienta de lectura, salvo ``buscar_trabajos_similares``, que es la
búsqueda híbrida (``SearchPort``). Cada uno es una transacción de solo
lectura con la cuenta fijada (RN-10) y devuelve un DTO estructurado, nunca
texto: las cifras que enseña el chat salen de aquí (RF-CO-02) junto con los
documentos que las respaldan (RF-CO-03).

Los parámetros los valida antes el esquema de la herramienta
(``application/agent``); aquí se vuelven a comprobar los límites, porque
estos casos de uso no saben quién los llama.
"""
