"""Capa de interfaz (PySide6).

Regla que se respeta en todo el paquete: la interfaz **no manipula PDFs**. Pide
al ``AppController`` que lo haga, y este delega en ``PDFEngine``,
``PlacementEngine`` y ``BatchProcessor``. Todo el trabajo pesado ocurre fuera
del hilo principal para que la ventana nunca se quede congelada.
"""
