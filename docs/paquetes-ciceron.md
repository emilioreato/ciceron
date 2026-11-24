# Crear aplicaciones para Cicerón

Cicerón instala apps desde archivos `.ciceron` y `.zip`. Las muestra en **General** y puede añadirlas al dock. Las aplicaciones de terceros se ejecutan en su propio proceso y pueden distribuir un ejecutable de Windows o un script de Python.

## Instalar, compartir o quitar una app

- **Instalar.** En **General → Importar app**, elige el archivo `.ciceron` o `.zip`. Si quieres instalar Happy Birthday, también puedes elegirla en **General → Apps incluidas**.
- **Actualizar.** Importa la versión nueva. Cicerón reconoce la app por su ID aunque cambien el nombre y el icono. Conserva sus datos y los ajustes compatibles. Importar de nuevo el mismo archivo repara la instalación si faltan archivos o se alteró su contenido.
- **Exportar.** En el menú **···** de la app, elige **Exportar app…** y guarda el archivo en el formato que prefieras. Contiene la versión instalada, sus recursos y sus valores predeterminados. Para trasladar los ajustes personales y los datos que la app declara portables, usa **Ajustes → Datos**.
- **Desinstalar.** En el menú **···**, elige **Desinstalar app…**. Cicerón quita la app de la biblioteca, del dock y de sus accesos en Inicio. Los datos y ajustes quedan disponibles para una reinstalación.

## Instrucciones para una IA que crea una app

1. Elige un ID estable como `local.notas`. Conserva ese ID en toda actualización.
2. Elige un `.exe` con los componentes que necesite o un `.py`/`.pyw` compatible con Python 3.12 a 3.14. Para una miniapp Python sencilla puedes usar Tk y la biblioteca estándar. Comprueba que el punto de entrada funciona desde su carpeta.
3. Coloca `ciceron.json` en la raíz de la distribución y añade el punto de entrada, el icono opcional y los recursos. Para trasladar registros persistentes, declara sus nombres y la versión de su formato.
4. Ejecuta el empaquetador de este repositorio y valida su salida. El empaquetador y Cicerón usan el mismo validador.
5. En **General → Importar app**, selecciona el `.ciceron` o `.zip`. Abre la app, revisa su icono y verifica los ajustes declarados desde el menú **···**.
6. Para publicar un cambio, aumenta `version`, valida el paquete y vuelve a importarlo. Comprueba que se mantiene la configuración. Importa el mismo archivo dos veces y desinstálalo para verificar el ciclo completo.

Desde la raíz de Cicerón, con su entorno virtual de desarrollo preparado

```powershell
& .venv/Scripts/python.exe scripts/paquete.py crear C:/ruta/distribucion .salida/mi-app.ciceron
& .venv/Scripts/python.exe scripts/paquete.py validar .salida/mi-app.ciceron
```

El validador imprime ID, versión y huella de contenido en JSON. Devuelve código de salida 1 si el paquete falla.

## Distribución

```text
distribucion/
  ciceron.json
  MiApp.exe
  icono.png
  recursos/
    ...
```

Ambas extensiones usan el mismo formato ZIP. `ciceron.json` puede estar en la raíz del archivo o dentro de una única carpeta que contenga toda la app. Usa rutas relativas con `/` y nombres compatibles con Windows. El límite es 1 GiB descomprimido, 12 000 entradas y 64 KiB para el manifiesto. El icono admite PNG o ICO de hasta 2 MiB. Las rutas del manifiesto son relativas a la carpeta donde está `ciceron.json` y deben coincidir con los nombres de los archivos.

Para distribuir una app como parte del proyecto, coloca su carpeta con `ciceron.json` en `paquetes/`. Cicerón descubre las carpetas directas en **Apps incluidas** y las instala por el mismo flujo de validación. Las distribuciones del centro incorporan la carpeta de Happy Birthday.

## Manifiesto de versión 1

```json
{
  "schema": 1,
  "id": "local.mi-app",
  "version": "1.0.0",
  "name": "Mi aplicación",
  "description": "Descripción breve para la biblioteca.",
  "entrypoint": "MiApp.exe",
  "args": ["--modo", "normal"],
  "icon": "icono.png",
  "dock": {"visible": true, "wheel": "passthrough"},
  "settings": [
    {"id": "tema", "label": "Tema", "type": "choice", "choices": ["Sistema", "Claro"], "default": "Sistema"},
    {"id": "letra", "label": "Tamaño de letra", "type": "integer", "min": 10, "max": 26, "default": 14},
    {"id": "encima", "label": "Mantener encima", "type": "boolean", "default": false},
    {"id": "titulo", "label": "Título de la ventana", "type": "text", "default": "Mi aplicación"}
  ]
}
```

| Campo | Contrato |
| --- | --- |
| `schema` | Entero obligatorio. Usa `1`. |
| `id` | Obligatorio. Hasta 80 caracteres. Usa letras ASCII minúsculas, dígitos y guiones en al menos dos segmentos separados por puntos. Empieza por letra. |
| `version` | Obligatoria. Tres enteros sin ceros a la izquierda, de hasta seis dígitos cada uno. Cicerón compara los números. |
| `name` | Obligatorio. Hasta 80 caracteres visibles. |
| `description` | Opcional. Hasta 240 caracteres. |
| `tags` | Opcional. Hasta 12 etiquetas de 32 caracteres para buscar en General y en Inicio de Windows. Las ediciones del usuario se guardan en su perfil por ID de paquete y se conservan al actualizar la app. |
| `entrypoint` | Obligatorio. Ruta relativa del `.exe`, `.py` o `.pyw` dentro del paquete. |
| `python` | Versión mínima para `.py` y `.pyw`. Se admite `"3.12"`, `"3.13"` o `"3.14"`. |
| `args` | Opcional. Hasta 32 argumentos literales de hasta 512 caracteres. Se pasan como lista al ejecutable. |
| `icon` | Opcional. Ruta de un PNG o ICO. Cicerón usa ese icono en su biblioteca y en el acceso de Inicio de Windows, que convierte PNG a ICO cuando hace falta. |
| `dock.visible` | Opcional. Por defecto `true`. Usa `false` para una app visible solo en la biblioteca. |
| `dock.wheel` | Opcional. `passthrough` deja que la rueda sobre el icono llegue a la aplicación de fondo. `consume` evita ese reenvío solo encima de ese icono. |
| `settings` | Opcional. Hasta 24 ajustes con `id`, `label`, `type` y `default`. Declara `"portable": false` para excluir rutas locales u otras preferencias del equipo. Los IDs usan minúsculas ASCII, números y guiones bajos, con letra inicial y hasta 40 caracteres. |
| `data` | Opcional. Objeto con `version` entera positiva y una lista `files` de hasta 256 rutas relativas de archivos persistentes. |

Los tipos de ajuste son `boolean`, `text` de hasta 512 caracteres, `integer` con `min` y `max` entre −1 000 000 y 1 000 000, y `choice` con entre 1 y 24 opciones de texto distintas. En un ajuste `text`, declara `"multiline": true` para mostrar un editor de varias líneas que admite hasta 8192 caracteres. Cicerón valida los valores al empaquetar y al guardarlos. Rechaza campos desconocidos del manifiesto.

## Contrato al ejecutar

Cicerón lanza el programa con su carpeta de distribución como directorio de trabajo. El programa recibe estas variables de entorno

| Variable | Contenido |
| --- | --- |
| `CICERON_APP_ID` | ID del manifiesto. |
| `CICERON_APP_DATA` | Carpeta persistente para notas, preferencias o archivos de trabajo de la app. |
| `CICERON_APP_SETTINGS` | Ruta al `settings.json` UTF-8 que escribe Cicerón. Contiene los valores elegidos y los valores por defecto que falten. |

Lee los ajustes al iniciar. Si quieres aplicar cambios mientras la app ya está abierta, vuelve a leer ese archivo desde tu propio código. Usa `CICERON_APP_DATA` para archivos modificables. Cada versión del paquete tiene su propia carpeta de código y recursos.

Si distribuyes Python directamente, Cicerón puede usar el intérprete compatible que ejecuta el centro o buscar una instalación de CPython compatible de 64 bits entre 3.12 y 3.14. Los `.pyw` se abren con `pythonw.exe` y los `.py` con `python.exe`. La miniapp usa las dependencias disponibles para ese intérprete. Para distribuir una app Python con su runtime y dependencias, usa un paquete con punto de entrada `.exe`.

El manifiesto controla la rueda sobre el icono de Cicerón. Tu ejecutable controla el ratón en su propia ventana. Por ejemplo, puedes declarar un ajuste booleano para «Mantener encima» y aplicarlo al crear la ventana. Puedes hacer lo mismo con el estilo de captura, atajos o modos de puntero. Los permisos de Windows para micrófono, captura y automatización se gestionan al ejecutar la app.

### Compartir eventos de día completo

Agenda, el almanaque de Happy Birthday y el selector de fechas del Timer consultan los mismos eventos. Cada app puede publicar un archivo UTF-8 en `CICERON_CALENDAR_DIR`, con el ID de la app como nombre y extensión `.json`. Sustituye el archivo mediante una escritura atómica y conserva un ID estable por evento. Ejemplo de una entrega:

```json
{"schema":1,"events":[{"id":"entrega-24","date":"2026-12-04","title":"Entregar el proyecto"}]}
```

Las fechas son locales y de día completo en formato ISO `AAAA-MM-DD`. La app de origen edita y exporta sus datos. Happy Birthday aporta sus aniversarios y el Timer aporta su objetivo activo. Agenda guarda sus eventos personales en `datos/calendario/ciceron-eventos.json`. «Usar en Timer» prellena la fecha y el título en el formulario del Timer. El objetivo se actualiza al pulsar «Empezar».

### Diseñar un panel del dock

- Usa widgets y layouts de Qt para los controles, `panel('title', …)` para el encabezado y los roles `primary` y `quiet` para los botones. Deja que `AttachedPanel` gestione la posición, el vidrio, los subpaneles y el cierre. Happy Birthday se integra mediante `birthday_host.py` y reutiliza los datos del paquete instalado.
- Usa `open_subpanel` para pantallas secundarias. Mantén una acción principal clara y deja los ajustes secundarios en el menú de la app.
- Cuando el panel dibuja el vidrio, evita añadir otra superficie de captura encima. El compositor PyOpenGL debe mezclar los controles redondeados sobre el vidrio base con alfa premultiplicado. Un píxel transparente de una esquina debe conservar el material de abajo.
- La bandeja del sistema pertenece a Cicerón y tiene un solo icono. Las apps creadas para el proyecto muestran sus acciones en Cicerón y no crean iconos propios con `QSystemTrayIcon`, `Shell_NotifyIcon` o mecanismos equivalentes. Las apps integradas envían avisos por el host del centro; Happy Birthday usa `BirthdayHost` y el icono de Cicerón. Mantén la lógica de fondo independiente de la visibilidad del panel y comprueba apertura, cierre y avisos con el panel oculto. Los programas externos que el usuario solo vincula conservan sus propios comportamientos.
- Para componer el formulario usa [Qt Widgets y los layouts de PySide6](https://doc.qt.io/qtforpython-6/overviews/qtwidgets-layout.html). Para comprobar la mezcla del vidrio, usa PyOpenGL y la referencia de [mezcla alfa de OpenGL](https://registry.khronos.org/OpenGL-Refpages/gl4/html/glBlendFunc.xhtml). En este repo, `tests/centro.py` y `tests/contraste_vidrio.py` sirven como base para probar la interacción y el render.

Una miniapp Python con ventanas Qt puede usar el material compartido cuando el centro se ejecuta desde fuentes. Si `CICERON_UI_ROOT` está presente, añade esa ruta a `sys.path` y usa `MiniappDialog` de `miniapp_ui` como base de la ventana. El diálogo usa los ajustes de apariencia del centro indicados por `CICERON_UI_CONFIG`. Mantén una alternativa si el centro no proporciona ese módulo. `paquetes/happy-birthday/` contiene un ejemplo con ventana propia y datos portables.

## Almacenamiento y versiones

- **Instalar.** Cicerón valida el ZIP y sus rutas, extrae en una carpeta temporal y activa la versión cuando la extracción está completa. El ejecutable usa los permisos de tu cuenta de Windows.
- **Reimportar.** El mismo ID, versión y contenido deja una sola entrada. Cambiar el contenido con el mismo número produce un error. Una versión inferior a la instalada también produce un error.
- **Versiones.** Las actualizaciones requieren el mismo ID y una versión superior. Mantén los IDs de los ajustes que sigan representando la misma preferencia. Si cambia su tipo o deja de admitirse un valor guardado, Cicerón usa el valor predeterminado de la nueva versión. Cierra la versión anterior si la tienes abierta.
- **Desinstalar.** Si hay archivos en uso, Cicerón vuelve a intentar retirarlos al arrancar. Puedes localizar los datos antes de desinstalar desde **Abrir carpeta de datos**.
- **Rutas.** Las versiones, el registro de paquetes y los datos persistentes están bajo `Aplicacion\datos\`: paquetes en `paquetes\` y datos por aplicación en `datos-apps\<id>`. Los accesos a ejecutables dentro de `Aplicacion\` se guardan relativamente; los accesos a programas externos conservan su ubicación externa. Las apps deben usar `CICERON_APP_DATA` para escribir sus datos; no deben guardar archivos modificables junto al ejecutable.
- **Mover el centro.** Mueve `Aplicacion\` completa y ejecuta `Reparar integracion.bat` en su nueva ubicación. Las rutas internas se calculan desde el ejecutable y el directorio de cada paquete.
- **Retirar el centro.** `Desinstalar.bat` retira Cicerón y conserva `Aplicacion\datos\` y la extensión para que puedas recuperarlas al reinstalar el centro.

## Ejemplo reproducible

[Notas de ejemplo](../paquetes/ejemplo/) guarda una nota en la carpeta de datos y lee sus ajustes al abrir. `qt_notes.py` usa el vidrio compartido de Cicerón. `notas.pyw` conserva un editor básico para entornos sin el runtime Qt. El empaquetador incluye ambas interfaces.

```powershell
& .venv/Scripts/python.exe paquetes/ejemplo/crear.py
& .venv/Scripts/python.exe scripts/paquete.py validar .salida/notas-ejemplo.ciceron
```

Importa el resultado. En **··· → Ajustes de la app**, cambia el tema o el tamaño de letra y abre la app. Guarda una nota, vuelve a importar el paquete y comprueba que solo figura una entrada. Desinstala e instala de nuevo. La nota y las preferencias deben seguir ahí.

Para preparar otra miniapp, empieza con `ciceron.json` y su punto de entrada. Para Python, estos campos mínimos ilustran también cómo declarar un futuro JSON de datos:

```json
{
  "schema": 1,
  "id": "local.registros",
  "version": "1.0.0",
  "name": "Registros",
  "entrypoint": "registros.pyw",
  "python": "3.12",
  "data": {"version": 1, "files": ["registros.json"]}
}
```

## Trasladar datos entre perfiles

1. Guarda y cierra las aplicaciones elegidas y cualquier editor externo que esté modificando sus archivos. En **Ajustes → Datos → Exportar**, selecciona las apps y guarda un solo `.ciceron-datos`. Las preferencias generales del centro se eligen aparte y empiezan desmarcadas.
2. En el otro perfil instala las apps compatibles y abre **Ajustes → Datos → Importar**. Cicerón valida el ZIP antes de mostrar las apps. La compatibilidad usa su ID, la versión de datos, los archivos declarados y los tipos de ajuste. Las apps ausentes o incompatibles aparecen con el motivo.
3. Revisa la selección. Si ya hay datos, la aplicación se omite por defecto. Al marcarla para reemplazo se guarda la carpeta anterior en `datos\respaldos-datos\`. Los archivos propios del equipo que no estén declarados y los ajustes marcados como locales se conservan al restaurar.

El contenedor ZIP lleva un manifiesto `datos.json` con esquema 1, los IDs y las versiones de datos, los ajustes portables y las rutas de archivos incluidos. Los bytes de cada archivo conservan su formato. Cicerón mantiene un bloqueo mientras una app lanzada desde el centro siga activa y verifica que los archivos no hayan cambiado durante la exportación. Para SQLite, cierra la conexión y consolida el registro antes de exportar. Declara únicamente archivos de datos y escribe sus actualizaciones con sustitución atómica. Usa una nueva versión de datos si cambia su formato de forma incompatible. El paquete de traslado es de datos y puede contener información personal legible.
