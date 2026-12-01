# Bitácora de Cicerón

Aquí se puede registrar cómo evolucionó el proyecto y por qué se tomó cada decisión. Para añadir una entrada basta con una fecha, un título y unas líneas de contexto. Puedes enlazar el boceto, el archivo original o la revisión de Git que ayude a entenderla.

## Hitos documentados

| Fecha | Qué quedó registrado | Revisión |
| --- | --- | --- |
| 17 de noviembre de 2026 | Primera revisión del código en el historial del repositorio. Ya incluía el centro, la barra de Windows, la lente de escritorio, Pausa Feed y un ejemplo de miniapp. | `6e2bdf9` |
| 18 de noviembre de 2026 | La aplicación y los datos pasan a convivir en `Aplicacion\`. La carpeta completa puede trasladarse y sus integraciones de Windows pueden repararse en la nueva ubicación. | `ea21911` |
| 19 de noviembre de 2026 | Se incorpora Happy Birthday y se añade recarga desde fuentes. La identidad de las miniapps se comparte entre la biblioteca, los accesos y los avisos. | `0d23599`, `27028bf` |
| 19 de noviembre de 2026 | Liquid Glass y Gaussian blur pasan a presentarse como estilos distintos y se añade una galería de demostración con datos sintéticos. | `b6d4a0e` |

## Decisiones de uso recientes

### 1 de diciembre de 2026 · Vidrio y lectura del chat

Se conserva la esfera de voz con su refracción y su onda. El chat toma el color desenfocado del escritorio y concentra el relieve en el borde para dejar el texto en una superficie tranquila. Los borradores largos se desplazan dentro del editor y terminar una respuesta respeta la posición de lectura del historial. [Uso del chat](asistente-ia.md) · [Pruebas del asistente](../../tests/asistente.py) · [Pruebas de contraste](../../tests/contraste_vidrio.py)

### 1 de diciembre de 2026 · Ritmo e interrupción de la voz

Las pausas breves podían cerrar una frase mientras la persona todavía estaba pensando. El dictado rápido espera 1,2 segundos de silencio y la voz en directo baja a 0,9×. Repetir el atajo durante una respuesta la detiene. La próxima pulsación abre otro turno. Las órdenes de parada se reconocen en Windows con una lista local durante la respuesta. [Recorridos del asistente](asistente-ia.md)

### 1 de diciembre de 2026 · Escritura y voz en la misma conversación

Pulsar los subtítulos da foco al campo de escritura. El borrador puede crecer con el texto y quedar listo mientras llega la respuesta anterior. El botón de detener ocupa el lugar de Enviar mientras hay una acción en curso. Se redujeron los iconos y se suavizaron los bordes para dar más espacio al texto. [Recorridos del asistente](asistente-ia.md)

### 1 de diciembre de 2026 · Checkpoint de la barra de escritura

Se conserva el diseño de la revisión [`2c1cc34`](https://github.com/emilioreato/ciceron/commit/2c1cc342495a1ccb52c72bde335586bcf8c995bd), donde Añadir y Enviar quedan reducidos a iconos. La etiqueta local `checkpoint/asistente-barra-2026-12-01` permite recuperar ese punto. El siguiente ajuste centra el texto en el campo y amplía la barra de voz de 292 a 336 px para mostrar más subtítulos con un peso normal y un fundido en el borde de desborde.

### 1 de diciembre de 2026 · Corrección de la barra de voz

La cápsula flotante de 368 px daba demasiado peso a los subtítulos. La barra vuelve al borde superior con 264 px de ancho, texto blanco seminegrita y un desenfoque que se disuelve hacia la base y los lados. La esfera recupera su onda e iconos originales. El volumen modula suavemente su refracción interior. Un punto rojo da acceso a Conexiones si falta el proveedor. [Recorridos del asistente](asistente-ia.md)

### 1 de diciembre de 2026 · Acceso al asistente con teclado

El atajo global abre la voz aunque el ratón solo tenga los botones habituales. Ajustes muestra su selector cuando Windows no detecta botones laterales o estos no están disponibles para el asistente. Así se puede cambiar de combinación desde el equipo que la necesita. [Activación y atajos](asistente-ia.md)

### 1 de diciembre de 2026 · Subtítulos como acceso a la conversación

La cápsula de subtítulos es más baja y abre la conversación al pulsarla en cualquier punto. El texto blanco muestra lo que se dice y los avisos del turno. El desenfoque usa la luminosidad del escritorio con un tono perla para evitar dominantes azules y mantener legible el texto. La esfera se acerca a la cápsula y conserva el control del turno de voz. [Recorridos del asistente](asistente-ia.md)

### 1 de diciembre de 2026 · Subtítulos y conversación

La esfera abre el micrófono antes de preparar el vidrio. Cicerón conserva los primeros fragmentos de audio mientras conecta con OpenAI, siguiendo el recorrido de ASISOP. Se muestra un renglón de subtítulos encima de la esfera. Desde ahí se puede abrir el mismo chat en el que aparecen las consultas escritas y de voz. [Recorridos del asistente](asistente-ia.md)

### 1 de diciembre de 2026 · Preguntar con un gesto

El acceso rápido termina una frase al detectar una pausa. Ctrl+Adelante abre la voz y Ctrl+Atrás abre el editor. La voz rápida de OpenAI se elige en Conexiones y permite reproducir la respuesta conforme llega. La conversación con un borrador o archivos conserva la revisión antes de enviar.

De Leo adoptamos el gesto directo para consultas simples y las herramientas limitadas al contexto autorizado. Cicerón valida la solicitud de portapapeles contra la transcripción del turno. Los archivos se eligen en el editor y, cuando hay que recortar, se muestran los fragmentos que entran en la consulta. [Asistente de Cicerón](asistente-ia.md) · [Contrato de Leo en AssistOp](https://github.com/emilioreato/asistente-operacional/blob/main/application/docs/domains/leo.md)

### 30 de noviembre de 2026 · La gota del asistente

La voz abre una gota que desvía los píxeles capturados del escritorio. La misma gota termina el dictado, detiene una respuesta o abre la revisión cuando hay archivos adjuntos. El acceso de escritura va directo a la pregunta. Cuaderno y Conexiones quedan en Ajustes. Al volver a tocar la estrella de la barra o pulsar Escape, se libera el audio y se ocultan ambas vistas. El texto copiado se toma al enviar una pregunta que se refiera a él, para que copiar algo y preguntar sea un solo recorrido. [Recorridos del asistente](asistente-ia.md#primera-integración--29-de-noviembre-de-2026)

El toque desplaza el fondo alrededor de la gota y la amplitud del audio mueve su contorno. El desenfoque de los subtítulos se simplificó para que la animación de voz y el texto puedan avanzar sobre la última captura. [Cadencia de la captura y el primer fotograma](../../DESARROLLO.md#primer-fotograma-de-liquid-glass)

### 29 de noviembre de 2026 · Proveedores del asistente

Texto, dictado y lectura se eligen por separado para combinar servicios sin cambiar el acceso rápido. Las claves se asocian al proveedor y Windows las cifra para la cuenta que las guarda. El dictado se revisa antes de enviar una pregunta y la lectura remota se solicita desde el botón de lectura. [Configuración y contrato de conexión](asistente-ia.md#elegir-el-modelo-de-texto-y-la-voz)

Se separó la sesión del panel para que una futura aplicación compañera o independiente pueda reutilizar el manejo de turnos y fuentes. La aplicación que aloja el asistente conserva el control del micrófono, los atajos, las credenciales y los datos. [Opciones de integración](asistente-ia.md#cómo-puede-vivir-el-asistente)

El cierre y la suspensión cancelan el audio sin borrar el borrador. Los eventos duplicados de voz y los resultados tardíos de un archivo se descartan. La matriz de pruebas distingue esas recuperaciones de las comprobaciones con dispositivos y aplicaciones reales. [Matriz de resistencia](asistente-resistencia.md)

### 26 de noviembre de 2026 · Gesto de despliegue de la barra

La comparación conserva el primer rebaje, el compacto recortado y la flecha original. El recorte y la línea adicional se veían separados en modo oscuro. El diseño vigente recupera la mueca continua del primer rebaje con menos altura y una transición de luz en el mismo borde. [Variantes del despliegue](barra-despliegue.md)

### 24 de noviembre de 2026 · Base local del asistente

Se habilitó una prueba opcional para separar consulta, nota y contexto elegido antes de integrar audio o IA remota. El cuaderno conserva las entradas locales y permite exportar una selección para continuar en otra aplicación. [Alcance implementado y fases de la propuesta](asistente-ia.md#base-experimental--24-de-noviembre-de-2026)

### 23 de noviembre de 2026 · Asistente IA

El asistente se plantea como acceso rápido para preguntar por voz y reunir ideas y hallazgos. La escucha se activa por acción del usuario. El material reunido se puede llevar a ChatGPT para continuar el trabajo. La implementación y la elección del proveedor quedan para evaluación después de la actualización en curso. [Visión, investigación y fases propuestas](asistente-ia.md)

### 23 de noviembre de 2026 · Icono único en la bandeja del sistema

Cicerón es el punto único para abrir y gestionar sus aplicaciones. Las apps creadas para el proyecto no deben sumar iconos propios junto al reloj; sus avisos pasan por la bandeja de Cicerón. Los programas externos vinculados por el usuario siguen bajo el control de sus propios autores. [Contrato de aplicaciones](../paquetes-ciceron.md) · [Visión de Cicerón](README.md)

### 22 de noviembre de 2026 · Barra y rueda

Con varias pantallas, el lugar de la barra es el borde derecho del monitor situado más a la derecha. La rueda debe actuar sobre el contenido que está bajo el puntero. La implementación está en el código de trabajo. La comprobación con un navegador y dos monitores físicos quedó pendiente. [Dock](../../src/edge_dock.py) · [Reenvío de la rueda](../../src/windows_glass.py)

### 22 de noviembre de 2026 · Instalar y compartir apps

La entrada habitual para el usuario es un archivo ZIP o `.ciceron`. Una app que viene dentro del proyecto, como Happy Birthday, también se puede instalar desde **Apps incluidas**. Se puede compartir la versión instalada desde su tarjeta. El usuario traslada sus datos y preferencias desde **Ajustes → Datos**. [Contrato y recorrido de miniapps](../paquetes-ciceron.md)

## Material histórico

En la revisión `b590401` quedaron registrados dos encargos anteriores sobre interacción y acabado. Recogen los problemas y objetivos de entonces. Consulta el código y la guía vigentes para verificar el estado de cada punto.

- `Nuevo Documento de texto.txt` describe una revisión de alineación, contraste, controles y comportamiento del Timer.
- `Nuevo Documento de texto (2).txt` recoge la investigación sobre cambios rápidos de panel, menús y estados de navegación.

```powershell
git show 'b590401:Nuevo Documento de texto.txt'
git show 'b590401:Nuevo Documento de texto (2).txt'
```
