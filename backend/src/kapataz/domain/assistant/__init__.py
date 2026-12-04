"""Agente de consultas: catálogo de herramientas, lista blanca del turno y acciones pendientes.

Python puro (ADR-001). Los esquemas Pydantic de los parámetros de cada
herramienta viven en ``application/agent``; aquí solo está lo que no depende
de ningún framework: qué herramientas existen y si leen o escriben (§4.6),
qué se permite en cada turno (ADR-019) y la propuesta que confirma la
interfaz (``PendingAction``, ADR-018, RN-04).
"""
