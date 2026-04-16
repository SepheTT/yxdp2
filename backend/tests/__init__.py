"""Backend test package.

Cache-reset coupling now lives in ``app.core.config.reset_runtime_caches`` so
tests no longer need to monkey-patch ``get_settings.cache_clear()`` at import
time.
"""
