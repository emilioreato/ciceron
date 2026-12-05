# Desarrollo de Cicerón

La aplicación usa PySide6 y Qt desde `src/ciceron.pyw`. El instalador guarda una copia de la revisión elegida en `Aplicacion\_internal\src\` y prepara las dependencias en `Aplicacion\.entornos\`. Con `-FuentesVivas`, el centro ejecuta los módulos del repo y se relanza al guardarlos. Ambos modos usan `Aplicacion\datos\`. [Instalación y actualización diaria](INSTALL.md)

## Ejecutar desde el código

1. Ejecuta `scripts\Ejecutar en desarrollo.bat`. El preparador elige la versión estable compatible más reciente de Python 3.12 a 3.14 ya disponible y crea `.venv` con ella. Si no puede usar una versión del sistema, prepara Python 3.14.10 dentro de `.runtime\`.
2. La primera ejecución instala las versiones fijadas en `requirements.txt` (requiere Internet).
3. Usa la ventana **Cicerón · desarrollo**. Guarda sus datos en `.desarrollo\datos\`, con una instancia y un evento de activación propios. Puedes mantener abierta la copia diaria a la vez. El perfil de desarrollo tiene deshabilitados el registro del puente, los accesos de Inicio y el inicio automático.

Para actualizar dependencias ejecuta `scripts\preparar.bat`. Si el entorno se movió, no coincide con la versión de Python preferida o no pasa la verificación, el script conserva la carpeta anterior y crea un entorno nuevo en la ruta actual.

## Vincular la instalación diaria a fuentes vivas

Con `Aplicacion\` dentro del repositorio, ejecuta `Instalar.bat -FuentesVivas`. La copia diaria usará los módulos de `src\` y conservará su perfil en `Aplicacion\datos\`. Al guardar cambios en esos módulos, Cicerón se reinicia cuando no queda un diálogo modal abierto. Si una edición tiene un error de sintaxis, la instancia actual sigue funcionando; si falla el arranque desde el repositorio, el lanzador abre la copia estable y guarda el motivo en `datos\recarga-error.log`.

El instalador conserva el vínculo al volver a ejecutarlo desde el repositorio. Los cambios al instalador, a las dependencias o a la extensión requieren sus propios pasos. Si mueves `Aplicacion\` fuera del repositorio, pasa a usar su copia local. Para fijar una revisión, ejecuta `Instalar.bat -RevisionFija`; **Recuperar versión anterior** también activa código fijo.

## Crear e instalar el ejecutable

Las verificaciones normales se hacen desde el código. Si el usuario pide un paquete autocontenido de una revisión concreta, prepara una copia aislada y ejecuta allí `scripts\Crear EXE.bat`. Los resultados son `internos\Ciceron\Ciceron.exe`, `internos\Ciceron\_internal\` y `internos\CiceronHost.exe`. Cuando se autorice instalar ese paquete, ejecuta `Instalar.bat -Empaquetado`.

### Verificar una entrega

1. Identifica el commit de la entrega y comprueba el entorno con `scripts\preparar.bat --comprobar`. Ejecuta `scripts\Probar.ps1 -Graficos -Instalacion` en Windows. Para probar con otro entorno usa `-Interpreter` y verifica que sus versiones coincidan con `requirements-runtime.txt`. Registra la versión de Python, los fallos y los resultados de las repeticiones. Mantén las pruebas de instalación en sus perfiles temporales.
2. Prueba la distribución elegida en un perfil Windows de destino sin datos previos. Comprueba arranque desde Inicio, actualización con datos, recuperación y desinstalación. Si incluye el navegador, carga la extensión en un perfil de prueba y verifica que se comunica con el puente nativo. Si incluye el asistente, verifica una conversación con micrófono real y un aviso de Agenda tras reanudar Windows.
3. Antes de compartir, revisa el contenido de la distribución y calcula su SHA-256. Entrega la huella junto con la revisión de origen y las instrucciones de instalación. Excluye perfiles, credenciales, respaldos personales y entornos de desarrollo.

## Mover la carpeta y reparar la integración

1. Cierra Cicerón y las miniapps. Mueve la carpeta `Aplicacion\` completa y ejecuta `Reparar integracion.bat` desde la nueva ubicación, o usa **Estado → Reparar integración** en la versión instalada.
2. La reparación vuelve a apuntar los accesos propios, la entrada de inicio automático si estaba activa y el puente del navegador. Los accesos a programas externos conservan su destino. También puedes ejecutar `Instalar.bat -Reparar -InstallDir "D:\Mis programas\Cicerón"` desde el repositorio. Si una copia anterior a esta función ya se movió y aún carece de referencia a su ubicación previa, indica la carpeta anterior con `-PreviousRoot "C:\Ruta anterior\Aplicacion"`.
3. Si Chromium conserva la ruta antigua, abre la página de extensiones de cada perfil, retira la ficha que apunta a esa carpeta y usa **Cargar descomprimida** con la nueva `00 EXTENSION\`. Cierra y vuelve a abrir el navegador si aún tiene una conexión nativa de la ubicación anterior.

## Recuperar una versión

Una actualización que cambia componentes conserva en `Aplicacion\version-anterior\` el ejecutable, su runtime y, si estaban instalados, la extensión y el puente compatibles. Una reparación idéntica conserva el respaldo anterior. Para recuperarlo, cierra Cicerón y ejecuta `Recuperar version anterior.bat` dentro de `Aplicacion\`. El instalador comprueba las huellas del respaldo antes de copiarlo. Abre Cicerón y revisa la integración del navegador.

`internos\formato-datos.txt` declara el formato que escribe la revisión. Increméntalo cuando una revisión vaya a escribir datos que la anterior no pueda leer. Si cambia, el instalador crea `Aplicacion\datos-antes-de-actualizar-…\` antes de reemplazar el programa. La recuperación de la versión mantiene los datos actuales. Una versión anterior al soporte Python puede requerir el índice de paquetes anterior para mostrar su biblioteca.

Si una versión antigua necesita el formato anterior, cierra el centro y las miniapps, duplica el respaldo y conserva aparte una copia completa de los datos actuales. Recupera únicamente los archivos que necesites desde la copia del respaldo o prueba primero con ese respaldo en un perfil separado. Si vas a sustituir el índice completo para recuperar la biblioteca antigua, deja fuera del perfil activo el directorio actual `datos\` como copia identificada y copia el respaldo completo a un nuevo `datos\`. Para volver a la revisión reciente, conserva igualmente los cambios hechos mientras usabas la antigua antes de retornar a los datos actuales.

## Estructura

- `src/`: aplicación Qt. `ciceron.pyw` es el punto de entrada. `edge_dock.py` y `center_ui.py` componen la interfaz. `gpu_lens.py`, `lens_capture.py`, `window_glass.py` y `windows_glass.py` implementan los efectos y la integración con Windows. `app_packages.py` y `package_ui.py` administran las aplicaciones empaquetadas.
- `scripts/`: preparación del entorno, ejecución y compilación.
- `internos/`: instalador, reparación, desinstalación y lanzador de Windows. `preparar_fuentes.ps1` prepara el código y el entorno y `control_fuentes.ps1` solicita el cierre ordenado.
- `navegador/extension/`: fuente de la extensión. El instalador copia la fuente a `Aplicacion\00 EXTENSION\`, que se carga en el navegador. Chromium genera `_metadata/` al cargar la extensión. El archivo `Aplicacion\extension-path.txt` guarda una ruta relativa al directorio de la extensión.
- `Aplicacion\datos\`: preferencias, lista de aplicaciones, paquetes importados y datos persistentes de las apps. Se mantiene dentro de la instalación y no se borra al desinstalar.
- `tests/` y `navegador/tests/`: pruebas de escritorio, instalador y extensión.
- `paquetes/ejemplo/`: ejemplo del formato de aplicaciones de Cicerón.
- `docs/`: guías técnicas y [cuaderno del proyecto](docs/proyecto/README.md), con su visión, ideas y bitácora.
- `.venv/`, `.compilacion/`, `.salida/`: archivos locales de desarrollo generados al ejecutar los scripts; no se versionan.

Las rutas internas se forman respecto de `Aplicacion\`. El menú Inicio, Run y Native Messaging requieren rutas absolutas administradas por Windows. **Reparar integración** las recrea para la ubicación actual. El instalador y el arranque después de reiniciar deben comprobarse en el equipo de destino.

## Capturas de demostración

Las capturas usan datos de prueba y pueden conservar nombres de controles de la revisión en que se generaron. [General](assets/readme/ui/general-v2.png) · [Timer](assets/readme/ui/timer-v2.png) · [Almanaque](assets/readme/ui/annual-calendar.png)

Regenera las imágenes desde la raíz del repositorio en Windows. La galería usa fondos de prueba, OpenGL y FFmpeg para el GIF de voz.

```powershell
$env:QT_QPA_PLATFORM = 'windows'
.venv\Scripts\python.exe assets\readme\generate_ui_demo.py
```

## Ciclo de vida y estado

En la instalación desde fuentes, el lanzador abre el intérprete base de CPython con la ruta del entorno local. Así el centro y cada conexión del navegador usan un solo proceso Python cada uno, y conservan las dependencias de `Aplicacion\.entornos\`.

- Al iniciar, el centro elige el perfil desde su ubicación y recupera la configuración guardada. Los accesos del sistema activan la instancia diaria existente. El lanzador de desarrollo usa otra instancia y otro perfil.
- Al salir del centro, Qt detiene los temporizadores, desregistra las notificaciones de Windows y libera los efectos. Las miniapps lanzadas en procesos separados siguen su propio ciclo de vida. Ciérralas antes de mover la instalación o de trasladar sus datos.
- Una miniapp guarda su estado en la carpeta indicada por `CICERON_APP_DATA`. Para actualizar su código, vuelve a importar el paquete con el mismo ID. Declara explícitamente sus archivos persistentes y versiona su formato. Un JSON de recordatorios, por ejemplo, lo interpreta la miniapp. El centro solo valida y traslada su archivo.
- Programa el trabajo periódico de una app según la tarea. Un recordatorio diario puede comprobar la próxima fecha al arrancar o al reanudar y programar una comprobación para cuando corresponda. Los cierres y suspensiones deben poder interrumpir esa espera y la app debe volver a leer lo guardado al iniciar.

## Pruebas

Ejecuta `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\Probar.ps1` después de preparar el entorno. Usa Qt sin ventanas y Node.js para las pruebas de la extensión. Añade `-Graficos` desde una sesión interactiva de Windows con OpenGL para probar la lente y el contraste. Añade `-Instalacion` para probar los instaladores con claves del Registro temporales.

Ejecuta `powershell -NoProfile -ExecutionPolicy Bypass -File tests\instalacion.ps1`. Usa carpetas y una clave temporal aisladas del Registro, que elimina al terminar. Comprueba reinstalaciones, cancelación, actualización con un proceso de prueba, concurrencia, desinstalación y protección de entradas ajenas.

## Inicio de Windows

El instalador, la opción «Abrir al iniciar sesión» y el desinstalador comparten el valor `Ciceron` en `HKCU\Software\Microsoft\Windows\CurrentVersion\Run`. La primera instalación lo crea apuntando al ejecutable instalado; una reinstalación reemplaza el ejecutable y conserva el inicio desactivado si el usuario lo había desactivado. No se sobrescriben ni eliminan valores que apunten a otro programa. Al actualizar, el instalador migra la entrada antigua propia. La opción de la aplicación solo cambia el inicio desde el ejecutable instalado y rechaza cambios concurrentes. El desinstalador elimina únicamente la entrada propia y conserva la configuración.

Para comprobar la casilla de inicio sin tocar el Registro real, ejecuta `.venv\Scripts\python.exe tests\inicio.py`.

Las pruebas de instalación también fuerzan un fallo al actualizar el acceso directo y un cambio simultáneo en el Registro. Verifican que se restaure el ejecutable anterior y no se sobrescriba el cambio ajeno.

`tests\desarrollo.py` arranca dos procesos de Cicerón desde el código con perfiles distintos y verifica a cuál llega la activación. `tests\portabilidad.ps1` prueba el traslado a una ruta con espacios, la reparación y la recuperación con ejecutables simulados y claves de prueba. `tests\datos.py` prueba dos miniapps Python reales y una exportación selectiva. Los datos y las claves de estas pruebas son temporales.

`tests\fuentes.ps1` instala y abre una copia descartable desde Python, la actualiza, recupera la revisión anterior y prueba el traslado, el puente por stdio y la desinstalación. Usa el entorno de desarrollo como origen de dependencias para poder ejecutarse sin acceso a la red.

Para verificar el inicio y parada del contador, la fecha a medianoche, la hora opcional y el calendario, ejecuta `.venv\Scripts\python.exe tests\inicio_cuenta.py`. La prueba usa datos temporales.

## Integración del navegador

`navegador/extension` contiene la extensión MV3 y las reglas originales. `src/browser_bridge.py` implementa mensajería nativa por stdio, sin transmitir URL ni contenido de páginas. En la instalación desde fuentes, el host de Windows transmite esas mismas tramas al proceso Python. `src/browser_ui.py` y `src/browser_setup.py` proporcionan controles y registro por usuario. El identificador de extensión está fijado mediante la clave pública del manifiesto y debe coincidir con el origen permitido en el instalador. Publicar una extensión firmada requerirá gestionar una clave de firma y una migración de ID.

Pruebas: `node --test navegador\tests\*.test.cjs` y `.venv\Scripts\python.exe tests\browser_bridge.py`, `.venv\Scripts\python.exe tests\browser_ui.py` y `powershell -NoProfile -ExecutionPolicy Bypass -File tests\navegador_instalacion.ps1`. La carga manual de una extensión desempaquetada y su integración real deben verificarse en cada navegador y perfil.
# Material de las ventanas

Las tres versiones comparten las páginas, los diálogos, la navegación y las acciones. Para añadir un menú, construye sus controles Qt una sola vez. Usa `GlassDialog` para los diálogos de Cicerón y pasa `attached=True` cuando la barra los aloje. Los formularios declarados en paquetes usan el mismo diálogo y heredan la versión elegida. Una aplicación lanzada en otro proceso controla sus propias ventanas.

`center_ui.py` define las versiones y su estilo. En V3, `draw_clear_material` usa la textura de fondo ya capturada y las posiciones visibles de botones y campos para dibujar el desenfoque directamente en la GPU. Conserva transparentes los contenedores intermedios y usa nombres de rol para las excepciones de estilo.

### Primer fotograma de Liquid Glass

En modo de ahorro, el dock usa su material de reserva, los diálogos de vidrio reducen la frecuencia de captura y la lente y la estela limitan su cadencia a 30 actualizaciones por segundo. El gesto del borde superior se suspende mientras esté activo el ahorro. Cuando el puntero se aleja del dock plegado, la comprobación de proximidad pasa a intervalos de 350 ms o 700 ms en ahorro.

Al cambiar de tema en la aplicación que queda debajo y abrir Cicerón inmediatamente, Windows puede entregar un primer recorte del tema anterior aunque la ventana y sus coordenadas sean las mismas. El acercamiento a la flecha solo prepara el capturador. La barra, el panel acoplado y los diálogos independientes confirman el tono con dos lecturas consecutivas de la apertura actual. El hilo de captura separa las lecturas con la sincronización del compositor y solo publica un resultado confirmado bajo el identificador de esa apertura. Si el tono o la región cambian entre lecturas, se vuelve a comprobar. El material y los controles se presentan juntos con la última lectura confirmada. [Referencia de DwmFlush](https://learn.microsoft.com/en-us/windows/win32/api/dwmapi/nf-dwmapi-dwmflush)

Conserva esta garantía al optimizar el arranque. La ventana anterior, las muestras adelantadas y las respuestas de una apertura cancelada pueden tener las coordenadas correctas y aun así producir un destello. Si se agota el plazo al desplegar la barra, la flecha empieza a moverse y el vidrio sigue transparente hasta que la captura en vivo entrega un recorte nuevo. El vidrio aparece gradualmente con el tono de esa imagen, incluso si el despliegue ya empezó. Los paneles y diálogos muestran su estilo base si se agota su plazo. La sincronización adicional pertenece a la apertura y deja libre el hilo de interfaz y el capturador durante el reposo. Mantén también la barrera que impide que DXGI vuelva a publicar un recorte anterior al retomar la captura normal del dock.

`tests/window_glass_capture_async.py` simula respuestas atrasadas y una secuencia de tema anterior, tema nuevo y confirmación. `tests/contraste_vidrio.py` verifica el primer fotograma con fondos claros y oscuros de Windows. Para una comprobación manual, cambia el tema de una pestaña visible y abre inmediatamente la barra y un panel. Repite en ambos sentidos y con la barra recién plegada.

El panel acoplado solicita su captura con la ventana invisible mientras Qt prepara OpenGL. Si Windows ajusta la geometría al mostrar la ventana, se descarta la muestra de las coordenadas anteriores. El despliegue se acorta cuando la preparación ya ha consumido parte del tiempo de apertura.

El asistente incorpora su capa OpenGL antes de mostrar la ventana por primera vez. Si se agrega sobre un diálogo ya visible, Qt puede recrear el HWND y emitir una secuencia de cierre y reapertura que cancela el dictado. La vista de voz conserva sus dimensiones y presenta la captura confirmada mediante un único fundido. La transcripción, la respuesta y el paso a revisión ocurren en esa misma ventana.

La gota permanece invisible mientras se confirman las dos lecturas de esa apertura. El fundido de 105 ms afecta a la ventana completa con el vidrio ya dibujado. Si la captura no se puede iniciar o agota su plazo, aparece el control con un contorno y fondo transparente. El círculo del asistente en la barra deja un margen de pintura para que la máscara nativa no corte los píxeles suavizados por el shader.

Si el asistente está habilitado, la preparación posterior al arranque inicializa el contexto y el shader OpenGL sobre un framebuffer vacío, con la ventana oculta. La primera captura de cada apertura se solicita cuando Qt tiene la geometría y confirma dos muestras de esa apertura. Cerrar la vista cancela la espera y libera la captura. El contexto gráfico y el último estilo aplicado se conservan para que reabrir sobre el mismo tono evite inicializar el shader y aplicar las hojas de estilo de nuevo. La preparación mantiene el micrófono y la red inactivos.

Al iniciar una consulta de voz en Windows, el dispositivo de entrada se abre en un hilo de trabajo. El temporizador de voz anuncia la escucha cuando el dispositivo ya capta audio. Si se cancela antes, el dispositivo se libera al terminar de abrirse. El dictado local captura el audio antes de iniciar el reconocedor de Windows y le pasa la toma en memoria. La esfera reutiliza su hoja de estilo cuando se conserva el mismo estado y tono del vidrio. La ventana de voz compila solo el programa OpenGL de su material.

La onda y la deformación por audio reutilizan la última textura del escritorio. Después del primer fotograma confirmado, el capturador toma un recorte cada 40 ms y la interfaz consulta el último resultado sin interrumpir una lectura en curso. Cuando una lectura tarda más que su intervalo, el capturador espera un intervalo completo antes de volver a leer. También compara cada recorte con el anterior para evitar volver a subir los mismos píxeles a la GPU. Los fondos del editor y los subtítulos usan un desenfoque gaussiano sobre esa textura, con un fundido lateral más ancho en la vista de voz. El shader tiene su propio temporizador durante la voz y la onda.

El editor y los subtítulos se funden dentro del mismo diálogo y sobre la misma captura. La gota se desliza hacia el borde derecho del chat y vuelve al centro cuando se recupera la vista de voz. La máscara sigue las superficies visibles y deja libre el escritorio alrededor. Si el usuario invierte el gesto a mitad del recorrido, la animación continúa desde la posición alcanzada. El contorno de la gota se estabiliza cuando la señal vuelve a silencio, incluso con un dictado abierto o una respuesta pendiente.

Al abrir directamente el chat, el panel baja 12 px durante el fundido, con el campo de escritura enfocado desde la apertura. El chat ampliado calcula el espacio libre del monitor y lo asigna al historial después de reservar el espacio para el editor y los controles. La vista de voz recupera sus dimensiones al terminar la transición desde el chat.

Al ampliar o reducir la conversación, el panel interpola la geometría dentro de una única superficie nativa para evitar recrear el framebuffer en cada fotograma. El editor se centra y gana hasta 32 px de ancho. Las conversaciones recientes guardan solo las preguntas y respuestas visibles y se escriben de forma atómica en un hilo de trabajo.

La flecha inicia el despliegue en cuanto se confirma el gesto. La captura del fondo avanza en paralelo. La flecha sigue visible durante la espera y el vidrio aparece con su ancho completo al confirmar el primer fotograma. Si se agota el plazo, la primera imagen válida de la captura en vivo se conserva hasta terminar el fundido.

Mientras la barra está visible, comprueba periódicamente su posición nativa y recupera la flecha si quedó atascada en un despliegue sin panel. La reanudación de Windows y los cambios de pantalla disparan la misma comprobación. La recuperación no activa la ventana ni vuelve a mostrar una barra ocultada desde la aplicación.

El panel acoplado registra Raw Input mientras está abierto para detectar clics fuera de Cicerón. Los movimientos, la rueda y las sueltas conservan su entrega habitual a Windows. Si hay botones laterales configurados y detectados, un hilo comprueba el modificador y registra el hook síncrono solo mientras se puede usar el atajo. Si ya interceptó un clic, conserva el hook hasta que se suelta ese botón. El ratón normal queda fuera del hook el resto del tiempo. Cerca de la barra y el panel, el capturador lee con GDI y aplaza la inicialización de DXGI hasta que haya una solicitud que use esa ruta.
