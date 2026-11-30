# Cómo contribuir

Aceptamos contribuciones de equipos de [digital-gob-cl](https://github.com/digital-gob-cl) y de instituciones públicas asociadas.

## Antes de empezar

Para cualquier cambio no trivial, abre primero un issue y acuerda el enfoque antes de enviar un pull request. Las correcciones de erratas y de documentación pueden ir directo a un pull request.

Lee el [ADR](docs/ADR.md) antes de cambiar algo que este decida. Si un cambio modifica una decisión, el mismo pull request actualiza su registro. El ADR también indica qué queda fuera del alcance, como una abstracción OAuth/OIDC genérica o la configuración de otros endpoints del proveedor.

## Dónde va cada cambio

El comportamiento de ClaveÚnica se implementa una sola vez en Rust (`cu-sdk`, `cu-common`). Los bindings de Python y Bun/Node solo adaptan la API pública; la persistencia, la autorización y las sesiones pertenecen a la aplicación anfitriona. Los detalles están en [AGENTS.md](AGENTS.md#sdk-boundaries).

## Pruebas y commits

Un pull request debe pasar [todas las verificaciones](docs/CODESTYLE.md#checks). Prefiere pruebas de integración a través de la interfaz pública y ejercita en cada binding afectado los cambios al contrato compartido, como indica [AGENTS.md](AGENTS.md#tests). Las reglas de los commits también están en [AGENTS.md](AGENTS.md#commits).

## Asistentes de IA

Puedes usar asistentes de IA. Quien envía el pull request es responsable de él y debe entender cada cambio.

## Seguridad

No reportes vulnerabilidades en issues públicos. Escribe a [seguridad@digital.gob.cl](mailto:seguridad@digital.gob.cl) con los pasos para reproducirlas.

## Licencia

Salvo que indiques expresamente lo contrario, toda contribución que envíes para su inclusión en este proyecto se licencia bajo [Apache-2.0](LICENSE), según su sección 5, sin términos ni condiciones adicionales. La licencia no autoriza el uso del nombre ni del logo de ClaveÚnica; consulta las [condiciones de marca](README.md#license-and-trademarks).
