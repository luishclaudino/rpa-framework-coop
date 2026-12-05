[pytest]
testpaths = .
addopts = -ra --strict-markers -m "not integration and not gui"
markers =
    integration: requer sistemas externos, navegador ou credenciais reais
    gui: requer sessão de desktop interativa
