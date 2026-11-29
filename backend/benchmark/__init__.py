"""Isolated probe tooling for TwinMarketUI.

This package is deliberately separate from ``simulation`` (the formal engine).
It only calls the existing Agent decision entry point; nothing under
``simulation`` imports it.  The Studio control plane reads the task records it
persists under ``runs/_benchmark`` and launches each probe as a separate
worker process, so the HTTP process never imports the simulation package.
"""
