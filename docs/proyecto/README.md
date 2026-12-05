# Visión de Cicerón

Cicerón reúne herramientas personales en una barra discreta de Windows. Puedes llegar a tus aplicaciones, al Timer y a sus avisos desde el borde de la pantalla, y volver enseguida a lo que estabas haciendo.

Esta página es un punto de partida basado en decisiones ya expresadas y en el comportamiento documentado del proyecto. Puedes corregirla o ampliarla con tus palabras cuando quieras dejar claro por qué estás construyendo Cicerón de determinada manera.

## Principios de diseño

- **El escritorio sigue siendo el lugar de trabajo.** La barra ocupa el borde derecho del monitor situado más a la derecha. La rueda desplaza el contenido de Cicerón cuando admite scroll y, en los demás casos, se dirige a la ventana bajo el puntero. Volver a pulsar un icono abierto cierra su panel.
- **La bandeja del sistema es única.** Las apps creadas para Cicerón se abren y se gestionan desde Cicerón; sus avisos usan el icono central y no agregan iconos propios junto al reloj.
- **Las tareas frecuentes tienen un recorrido corto.** Desde General puedes instalar una app por archivo. Abrir, exportar y desinstalar son acciones de la propia app. Usa Happy Birthday como ejemplo para recorrer el ciclo completo. [Miniapps y datos](../paquetes-ciceron.md)
- **La instalación viaja con sus datos.** El programa y el perfil se guardan juntos en `Aplicacion\`. Una actualización de una miniapp mantiene su identidad y los datos del usuario. El traslado de datos personales se inicia desde Ajustes. [Instalación y mantenimiento](../../INSTALL.md)
- **El acabado visual acompaña al uso.** Liquid Glass y los otros estilos comparten los mismos controles. La interacción debe seguir siendo legible y ágil con el efecto desactivado. [Referencias de Liquid Glass](../referencias-liquid-glass.md)

## Barra y agenda compartida

En **Ajustes → Barra lateral → Cómo desplegar las aplicaciones** puedes elegir abrir las aplicaciones con la cuadrícula, encima de Ajustes, o al posar el puntero en el rebaje curvo de la base. Con el gesto, la primera app ocupa ese lugar y el grupo se repliega al retirar el puntero. Al pulsar una app principal, se repliegan las secundarias y se activa la app elegida. Las ediciones instaladas de Notas y Happy Birthday aparecen antes de Agenda. Desde los tres puntos de cada app en Mis aplicaciones puedes fijarla a la barra principal. Si la pantalla tiene menos espacio, **Todas las aplicaciones** abre el catálogo. `Ctrl+K` abre su buscador desde el centro.

**Notas** está disponible en General y junto a Agenda en el grupo de aplicaciones. Abre una ventana de escritura con un único borrador local que se guarda automáticamente y se recupera al volver a abrirla. Usa `Ctrl` mientras haces clic y arrastras desde cualquier parte de la nota para moverla. Las instalaciones de «Notas de ejemplo» conservan el mismo borrador.

**Happy Birthday** mantiene desplegado su grupo de aplicaciones mientras el panel abierto desde el gesto sigue visible. Dentro del panel, la rueda desplaza la lista de cumpleaños y los encabezados quedan fijos. La lupa junto a «Próximos cumpleaños» abre el filtro.

**Asistente de Cicerón** aparece en la barra como primer icono o en un botón separado, según Ajustes. El clic izquierdo abre el modo elegido y el clic derecho permite elegir entre **Voz en directo** y **Chat escrito**. El clic de la rueda sobre el icono alterna su posición. La esfera de voz, la transcripción y la respuesta aparecen juntas arriba, en el centro del monitor. Permite combinar servicios de texto, dictado y lectura. [Uso y conexión del asistente](asistente-ia.md#primera-integración--29-de-noviembre-de-2026)

**Agenda** reúne los eventos personales, los cumpleaños, el objetivo activo del Timer y los aportes de otras apps. Marca **Recordarme** para elegir la hora y, si querés, repetir el aviso cada día, de lunes a viernes o semanalmente. La bandeja de Cicerón entrega los avisos. Desde Agenda podés revisar los avisos recibidos, posponerlos o marcar un recordatorio como hecho. Si Cicerón estaba cerrado o el equipo suspendido, al volver se agrupan los avisos vencidos y las repeticiones continúan con su horario habitual.

Con la voz en directo de OpenAI o el chat de Luna y Sol, podés decir «Recordame dentro de 20 minutos que llame a Marta», «¿Qué recordatorios tengo?» o «Cambia el recordatorio de llamar a Marta a mañana a las diez». Podés pedir posponer, completar o eliminar un recordatorio identificable. Los cambios se guardan en la Agenda local. [Contrato de calendario](../paquetes-ciceron.md#compartir-eventos-de-día-completo)

## Dónde escribir

| Quiero dejar… | Lugar |
| --- | --- |
| Una explicación de lo que quiero que sea Cicerón | Edita esta página. |
| Una idea, una duda o una referencia que quiero explorar | Apúntala en [Ideas](ideas.md). |
| Por qué tomé una decisión o cómo llegué a un diseño | Añádelo a la [Bitácora](bitacora.md) con su fecha y contexto. |
| Cómo funciona hoy o cómo se prueba | Actualiza la guía correspondiente en [Desarrollo](../../DESARROLLO.md). |

Si tienes una nota larga, un boceto o una captura que explica una decisión, puedes guardarlo junto a la bitácora y enlazarlo desde la entrada correspondiente. Una frase sobre lo que querías conseguir suele ayudar más a quien retome el trabajo que una lista de archivos modificados.
