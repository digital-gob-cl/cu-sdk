# Cómo contribuir

Te damos la bienvenida. Recibimos contribuciones de equipos de la
[Secretaría de Gobierno Digital](https://github.com/digital-gob-cl) y de instituciones públicas
asociadas.

## Antes de empezar

- **Cambios pequeños:** envía directamente un pull request para corregir erratas o documentación.
- **Otros cambios:** abre primero un issue y acuerda el enfoque con el equipo.

Lee el [registro de decisiones de arquitectura](docs/ADR.md) antes de cambiar algo que este
decida. Si tu cambio modifica una decisión, actualiza el registro en el mismo pull request. El
registro también indica qué queda fuera del alcance del proyecto.

## Dónde va cada cambio

La integración con ClaveÚnica vive una sola vez en Rust, en `cu-sdk` y `cu-common`. Los paquetes
de Python, Bun y Node.js adaptan esa interfaz pública. Cada aplicación conserva sus datos, sus
reglas de acceso y sus sesiones. Revisa los detalles en [AGENTS.md](AGENTS.md#sdk-boundaries).

## Pruebas y commits

- Verifica que tu pull request pase [todas las revisiones](docs/CODESTYLE.md#checks).
- Prueba el comportamiento a través de la interfaz pública, en cada lenguaje afectado.
- Sigue las [reglas de pruebas](AGENTS.md#tests) y de [commits](AGENTS.md#commits).

## Asistentes de inteligencia artificial

Puedes usar asistentes de inteligencia artificial. Quien envía el pull request responde por él y
entiende cada cambio.

## Seguridad

Reporta las vulnerabilidades a
[ciberseguridad@digital.gob.cl](mailto:ciberseguridad@digital.gob.cl), con los pasos para
reproducirlas. Usa ese correo en lugar de un issue público.

## Licencia

Tus contribuciones se incluyen bajo la [licencia Apache-2.0](LICENSE), según su sección 5, salvo
que indiques expresamente otra cosa. La licencia cubre el código; revisa las
[condiciones de uso de la marca ClaveÚnica](README.md#licencia-y-marca).
