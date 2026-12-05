# Matriz de resistencia del asistente

150 escenarios con el comportamiento esperado y la evidencia disponible. A indica cobertura automatizada del comportamiento descrito, incluso con señales o dispositivos simulados. E indica una defensa presente en el código sin prueba específica en esta matriz. D indica una comprobación pendiente en escritorio, hardware o proveedor real. P indica implementación pendiente. Las pruebas de Qt y loopback no reproducen los controladores ni la convivencia con todos los programas de Windows.

Las pruebas de concurrencia viven en `tests/asistente.py` y `tests/asistente_nucleo.py`. Las recuperaciones conservan el borrador, aíslan las respuestas por solicitud y liberan el compositor aunque un archivo siga esperando al sistema. El lector cancelado deja de tomar más archivos cuando Windows devuelve el control.

## Reposo y recuperación

- El compositor conserva los textos de los borradores localmente, incluso si exceden el límite de envío. El guardado es atómico y se reintenta si falla. Los archivos adjuntos y los recortes que el asistente leyó por separado se vuelven a autorizar o adjuntar después de reiniciar.
- Si Windows demora en liberar la salida o la conexión deja de drenar la cola de audio, se cierra el turno con un aviso. Las pruebas simulan siete días transcurridos y un reproductor que no responde al cierre.
- La voz en directo cierra la burbuja tras 15 segundos de silencio o de pausa manual. La voz detectada localmente reinicia el plazo aunque el proveedor todavía no haya reconocido el inicio o el final de la frase. La prueba avanza el reloj, mantiene la sesión al detectar voz y verifica que reabrir tras el cierre automático conserva la conversación.
- Una respuesta final sin audio se conserva en el chat y devuelve la conversación a la espera. Los eventos tardíos de una conexión cerrada se descartan.
- Si el disco tarda, el escritor del historial conserva la actualización más reciente pendiente. La prueba bloquea la escritura mientras llegan 50 actualizaciones y verifica que el último historial queda completo.
- La barra libera una apertura que deja de recibir capturas y vuelve a intentar el efecto de vidrio en segundo plano. La prueba de arranque simula esta pérdida y comprueba que un plazo viejo no altera una apertura nueva.

## Validación local del 2 de diciembre de 2026

La referencia local y la rama remota coincidían en `4e3b488` al comenzar. Las pruebas usaron un perfil temporal, texto y PCM sintéticos, Qt offscreen y HTTP de loopback.

| Recorrido | Evidencia |
| --- | --- |
| Captura continua | A 24 kHz se comparó cada byte enviado con la entrada simulada a los 10, 20, 30 y 45 s. Una segunda orden de terminar produjo un solo commit de audio por toma. También se comprobó el último bloque parcial del dictado. |
| Apertura, pausa y cierre | Una apertura artificialmente lenta permitió cancelar desde Qt. Un segundo intento durante la liberación quedó bloqueado. Se probó el plazo de apertura y la liberación al devolver el control el dispositivo. El dictado descartó silencio y clips breves antes de llamar al proveedor. Una frase larga pudo continuar tras 1,3 s de pausa. |
| Privacidad | Peticiones directas en español e inglés, negaciones, ejemplos citados, estilo indirecto y contradicciones. La vista de revisión pudo autorizar un recorte para una cuenta nueva sin leerlo hasta enviar. |
| Borradores y turnos | Fallo mientras se escribe otra pregunta, recuperación del recorte, cambio de proveedor y de cuenta, cancelación seguida de otra consulta. Una interrupción de Realtime conservó el ID asignado al inicio, el recorte de la herramienta y el texto parcial presentado. |
| Transporte | Paquetes de 1, 2, 5, 23 y 4096 bytes, UTF-8 y CRLF partidos, eventos multilínea y terminador sin salto final. Se comprobaron JSON inválido, fin prematuro, respuestas limitadas y errores 401, 403, 429 y 500. La nueva consulta pudo completarse después de un fallo simulado. |
| Interfaz | Diagnóstico local de entrada con micrófono simulado, lectura de mensajes largos, selección, posición al llegar texto y apertura repetida. El formateo del chat escapa HTML y solo genera etiquetas de texto locales. |

### Medición reproducible

`tests/rendimiento_asistente.py` acepta como argumento opcional la carpeta `src` de la revisión a medir. Cada ejecución abre y oculta el editor 100 veces, entrega 1500 fragmentos a un chat visible y recorre 15 turnos de voz simulados. La tabla recoge la mediana de tres ejecuciones alternas por revisión, en procesos nuevos. La memoria es la variación del conjunto de trabajo del proceso después del calentamiento. Las muestras de CPU duran unos dos segundos cada una y tienen poca resolución.

| Métrica | 4e3b488 | Copia revisada |
| --- | ---: | ---: |
| Gesto hasta mostrar y procesar el editor en Qt | 4,67 ms | 3,33 ms |
| Gesto hasta invocar el dispositivo simulado | 0,088 ms | 0,110 ms |
| Final manual hasta el subtítulo con transcripción inyectada | 1,97 ms | 1,55 ms |
| Final manual hasta entregar el primer bloque a la salida simulada | 2,67 ms | 2,06 ms |
| Retorno de cancelar un turno de voz simulado | 0,99 ms | 1,01 ms |
| CPU del proceso con el panel oculto, porcentaje de un núcleo | 0,74 % | 1,50 % |
| Memoria tras 100 ciclos | +1,95 MiB | +1,82 MiB |
| 1500 fragmentos y presentación del resultado | 1471 ms | 66 ms |
| Intervalo p95 entre bloques simulados, objetivo de 20 ms | 20,91 ms | 20,88 ms |

La reducción más clara corresponde al chat, que agrupa los cambios de texto en ventanas de 40 ms. Cien ciclos no establecen el comportamiento después de horas de uso. La latencia percibida con Liquid Glass, el primer sonido audible, la sincronía con altavoces, las pausas de hablantes reales, Bluetooth y la recuperación tras una caída real de Internet requieren una sesión de escritorio con hardware y proveedor. Si un controlador queda bloqueado dentro de WinMM, Qt puede cancelar su operación y seguir respondiendo. El siguiente acceso al dispositivo depende de que el controlador libere al propietario anterior.

## Revisión con el acceso directo por voz

La revisión mantiene los 150 casos y sus estados de evidencia. El atajo y el icono de la barra empiezan un turno de voz. **Escribir** conserva la vía de texto. Los cambios afectan los casos 10, 13–14, 19, 21–28, 31–40, 44–50, 51–56, 71–78, 81–90, 101–110 y 121–130. Se comprueban el primer disparo del atajo, el texto debajo de la esfera y el envío y lectura automáticos. El caso 37 protege también las fuentes preparadas para otra pregunta. Las comprobaciones físicas, permisos, voz bidireccional continua y aplicaciones externas mantienen su estado pendiente.

## Micrófono y dispositivo

| Caso | Situación | Comportamiento esperado | Estado |
| --- | --- | --- | --- |
| 1 | Sin entrada predeterminada | Mostrar el fallo y ofrecer escribir | D |
| 2 | Permiso de micrófono denegado | Mantener el borrador y señalar dispositivo y permisos | D |
| 3 | Otra app tiene la entrada en exclusivo | Informar apertura fallida y permitir reintentar | D |
| 4 | Bluetooth cambia de perfil al hablar | Comprobar captura y salida después de volver a conectar | D |
| 5 | Desenchufar un USB a mitad de frase | Cerrar el turno, avisar y recuperar el dispositivo al reintentar | D |
| 6 | Cambiar dispositivo predeterminado durante la captura | Aplicar el cambio a la siguiente apertura | D |
| 7 | Moverse entre salida Bluetooth y altavoces durante la lectura | Verificar que se pueda detener el audio | D |
| 8 | Formato de entrada incompatible | Mostrar el fallo y probar una conversión con el dispositivo físico | D |
| 9 | Controlador lento en waveInOpen o waveInReset | Apertura y cierre fuera de Qt, plazo y exclusión verificados con entrada simulada. Medir en hardware | D |
| 10 | Cerrar con el micrófono abierto | Descartar el clip y liberar la captura | A |

## Dictado y transcripción

| Caso | Situación | Comportamiento esperado | Estado |
| --- | --- | --- | --- |
| 11 | Terminar una captura demasiado corta | No enviar y mostrar cómo reintentar | A |
| 12 | Silencio prolongado en un clip remoto | Detectar silencio localmente antes de gastar una consulta | A |
| 13 | Llegar a 20 segundos de captura remota | Cerrar el clip y procesar lo grabado | E |
| 14 | Límite y pulsación Terminar llegan juntos | Un solo cierre consume la captura | E |
| 15 | Motor local en español ausente | Mostrar error y dejar disponible el teclado | E |
| 16 | Windows no reconoce una frase | Dar salida de reintento sin alterar el borrador | E |
| 17 | Decir cifras, nombres propios o siglas | Comparar fidelidad y ofrecer edición antes del envío | D |
| 18 | Transcripción JSON sin texto válido | Mostrar fallo y volver a estado disponible | E |
| 19 | Transcripción llega tras cancelar o suspender | Ignorar el resultado tardío | A |
| 20 | Texto dictado más largo que el límite | Rechazar el resultado incompatible o pedir acortar antes de enviar | E |

## Atajos y foco

| Caso | Situación | Comportamiento esperado | Estado |
| --- | --- | --- | --- |
| 21 | Windows entrega dos WM_HOTKEY de voz en cola | Despachar solo el primero | A |
| 22 | Dos pulsaciones de voz casi simultáneas | Aplicar una separación mínima antes de permitir terminar | A |
| 23 | Mantener la combinación presionada | Solicitar MOD_NOREPEAT y comprobar el teclado real | D |
| 24 | El atajo está ocupado por otra app | Mantener el icono de la barra y el acceso desde General | E |
| 25 | Otro programa captura ambas combinaciones | Probar rutas accesibles y priorizar reasignación | P |
| 26 | Pulsar el atajo con Conexiones abierto | Enfocar el diálogo activo sin iniciar otra captura | E |
| 27 | Desactivar el asistente antes de que se despache el atajo | Eliminar el evento pendiente y liberar registros | E |
| 28 | Pulsar Escape o la × con una consulta activa | Ocultar el panel en un gesto y detener el audio. La respuesta escrita sigue llegando | A |
| 29 | Dictar «Resumí lo que copié» | Leer el texto al enviar y usarlo solo para la consulta actual | A |
| 30 | Probar teclado internacional, AltGr y escritorio remoto | Verificar combinaciones y fallback por ratón | D |

## Operaciones simultáneas

| Caso | Situación | Comportamiento esperado | Estado |
| --- | --- | --- | --- |
| 31 | Pulsar Hablar mientras se recibe texto | Mantener la operación en curso y no abrir el micrófono | E |
| 32 | Pulsar Preguntar durante el dictado | No iniciar una segunda operación | E |
| 33 | Detener Windows y solicitar voz inmediatamente | Esperar a que termine el proceso antes de habilitar el botón | A |
| 34 | Intentar leer mientras se importan archivos | Evitar operaciones de voz simultáneas con la preparación | E |
| 35 | Pulsar Preguntar repetidamente | Una sola solicitud pendiente en la sesión | E |
| 36 | Cancelar y recibir el resultado de la solicitud anterior | Descartarlo por identidad de solicitud o de respuesta HTTP | A |
| 37 | Terminar el dictado con un borrador o fuentes preparadas | Mostrar la transcripción en el compositor y pedir un envío explícito antes de compartir el borrador o las fuentes | A |
| 38 | Texto recibido justo al ocultar | Conservar el resultado sin iniciar lectura automática | A |
| 39 | Querer probar una voz durante otra operación | Bloquear Conexiones mientras la operación esté activa | E |
| 40 | Cicerón y una futura compañera solicitan micrófono | Definir propietario y arbitraje entre procesos | P |

## Ventanas y monitores

| Caso | Situación | Comportamiento esperado | Estado |
| --- | --- | --- | --- |
| 41 | Abrir desde una app ajena | Comprobar foco del compositor sin alterar su texto | D |
| 42 | Entrar desde una ventana elevada | Validar apertura y acceso visual frente a los límites de Windows | D |
| 43 | Aplicación a pantalla completa | Verificar la esfera y el acceso por atajo | D |
| 44 | Retirar el monitor donde estaba la esfera de voz | Comprobar recolocación en el monitor restante | D |
| 45 | Cambiar escala DPI con conversación ampliada | Verificar que controles y panel sigan alcanzables | D |
| 46 | Monitores con coordenadas negativas | Comprobar centrado en el monitor del puntero | D |
| 47 | Barra de tareas cambia área de trabajo | Comprobar recolocación tras el cambio de QRect | D |
| 48 | Cerrar y volver desde la barra con respuesta pendiente | Conservar la consulta preparada por el usuario | A |
| 49 | Abrir Cuaderno durante dictado | Ocultar el chat debe parar la voz | E |
| 50 | Cerrar el panel y volver a la app previa | Probar retorno de foco al editor, navegador y lector de pantalla | D |

## Suspensión y cierre

| Caso | Situación | Comportamiento esperado | Estado |
| --- | --- | --- | --- |
| 51 | Suspender mientras se captura | Descartar el audio, ocultar el panel y conservar el borrador | A |
| 52 | Suspender esperando transcripción | Abortar la solicitud y no aceptar el resultado posterior | E |
| 53 | Suspender con síntesis remota | Limpiar la cola de partes y cancelar audio | E |
| 54 | Suspender con prueba en Conexiones | Cerrar el diálogo y cancelar la prueba | E |
| 55 | Recibir suspensión y reanudación consecutivas | Volver a detener sin reabrir el micrófono | E |
| 56 | Cerrar Cicerón con audio activo | Detener recursos y liberar el atajo | E |
| 57 | Desactivar y volver a activar | Registrar de nuevo una sola vez | E |
| 58 | Recarga de fuentes mientras el asistente espera | Verificar que cierra el proceso y evita reenvío | D |
| 59 | Bloquear sesión sin suspender | Incorporar notificación específica y probar desbloqueo | P |
| 60 | Cambio rápido de usuario | Verificar que el micrófono no quede activo en la sesión anterior | P |

## Red y credenciales

| Caso | Situación | Comportamiento esperado | Estado |
| --- | --- | --- | --- |
| 61 | Cable o Wi-Fi desconectados antes de enviar | Dar error y mantener pregunta y adjuntos | E |
| 62 | Caída de red a mitad de respuesta | Ofrecer reintento sin confirmar un turno incompleto | E |
| 63 | HTTP 401 por credencial incorrecta | Indicar dónde revisar la clave | E |
| 64 | HTTP 403 por permisos | Distinguir acceso insuficiente de desconexión | E |
| 65 | HTTP 429 | Explicar límites y evitar reintentos automáticos que gasten saldo | E |
| 66 | Proveedor redirige a otro host | Rechazar redirección sin reenviar credenciales | A |
| 67 | Certificado inválido | Mantener la validación TLS y no aceptar excepciones automáticas | E |
| 68 | Proxy empresarial autenticado | Probar configuración real y mensajes útiles | D |
| 69 | Cuenta de Windows cambió | Volver a introducir la clave cifrada para la nueva cuenta | E |
| 70 | Desconectar una clave durante una consulta | Cancelar y aislar historial al cambiar de conexión | E |

## Respuestas del modelo

| Caso | Situación | Comportamiento esperado | Estado |
| --- | --- | --- | --- |
| 71 | SSE con eventos de texto y señal final | Mostrar fragmentos en el chat o la tarjeta de voz y cerrar un solo turno | A |
| 72 | Corte de flujo sin señal final | Informar respuesta incompleta y mantener borrador | E |
| 73 | SSE con un evento de error | Cancelar la solicitud | E |
| 74 | JSON vacío o con esquema inesperado | Mostrar error del proveedor sin perder entradas | E |
| 75 | UTF-8 de salida inválido | Rechazar respuesta incompatible | E |
| 76 | Salida supera el límite visible | Informar tamaño y mantener consulta para reintento | E |
| 77 | Texto llega gota a gota durante minutos | Respetar la duración total de la consulta detallada | E |
| 78 | Texto tardío tras pasar al proveedor de otra cuenta | Nunca incorporarlo al historial nuevo | A |
| 79 | Recibir HTML en lugar de JSON | Rechazar formato no compatible | E |
| 80 | Guardar la parte ya escrita tras una desconexión | Conservar el texto recibido con la etiqueta de respuesta parcial | A |

## Lectura en voz alta

| Caso | Situación | Comportamiento esperado | Estado |
| --- | --- | --- | --- |
| 81 | Respuesta larga | Dividir entre frases y reproducir por partes | A |
| 82 | Cancelar al cambiar de parte | Vaciar cola y no lanzar la siguiente | A |
| 83 | WAV con cabecera reconocible y sin cuerpo | Rechazar antes de reproducir | A |
| 84 | WAV truncado a mitad de datos | Rechazar antes de reproducir | A |
| 85 | Servidor responde con JSON donde se esperaba audio | Mostrar error de formato | E |
| 86 | Lectura falla en el fragmento intermedio | Informar fallo y liberar el reproductor | E |
| 87 | Reanudar exactamente en el fragmento fallido | Conservar índice de reanudación de forma explícita | P |
| 88 | Pulsar Hablar mientras Cicerón está leyendo | Evitar que se grabe su propia voz | E |
| 89 | Salida deshabilitada durante la lectura | Probar que el error se detecta o se puede cancelar | D |
| 90 | PowerShell no puede abrirse | Mostrar el fallo y reactivar controles cuando termine | E |

## Importación de archivos

| Caso | Situación | Comportamiento esperado | Estado |
| --- | --- | --- | --- |
| 91 | Archivo de red tarda más que el plazo de interfaz | Liberar el compositor y descartar el resultado tardío | A |
| 92 | Cancelar importación con Detener | Recuperar controles y detener el lote entre archivos | E |
| 93 | Repetir importación mientras la anterior termina | Mantener un único lector activo y mostrar estado | A |
| 94 | Respuesta del lector anterior tras iniciar otro | Rechazar por generación | E |
| 95 | Arrastrar una mezcla de formatos | Conservar textos válidos y avisar de los rechazados | A |
| 96 | Archivo desaparece antes de abrir | Incluirlo entre los rechazados | E |
| 97 | Archivo excede 256 kB | Limitar lectura y dar mensaje práctico | E |
| 98 | Añadir más de 16 archivos | Rechazar el lote con el límite visible | E |
| 99 | Cambiar de conexión con archivos cargados | Vaciar las fuentes del proveedor anterior | A |
| 100 | Carpeta virtual, nube o volumen sin conexión al salir | Probar el cierre con lectura pendiente del controlador | D |

## Portapapeles y contexto

| Caso | Situación | Comportamiento esperado | Estado |
| --- | --- | --- | --- |
| 101 | Abrir por primera vez con algo sensible copiado | Leer portapapeles solo al enviar una pregunta que se refiera al texto copiado | A |
| 102 | Copiar otro recorte antes de reintentar | Mantener el recorte de la consulta original | A |
| 103 | Pedir el texto copiado y encontrar el portapapeles vacío | Mostrar un aviso y conservar el borrador | A |
| 104 | Portapapeles de más de 16.000 caracteres | Recortar el contexto y marcar el corte | A |
| 105 | Cambiar pregunta después de revisar extractos | Recalcular fragmentos para el nuevo texto | E |
| 106 | Seleccionar archivos con el mismo nombre | Etiquetar extractos con índice y líneas | E |
| 107 | Contexto pegado ocupa todo el presupuesto | Aplicar el límite y reflejarlo en vista previa | E |
| 108 | Documento contiene órdenes ajenas | Tratarlo como datos y evaluar que el modelo mantenga la tarea | D |
| 109 | Quitar una fuente antes de preguntar | Eliminarla del contexto enviado | E |
| 110 | Copiar desde un navegador o editor sin soporte de selección directa | Usar el portapapeles como ruta actual | E |

## Cuaderno y persistencia

| Caso | Situación | Comportamiento esperado | Estado |
| --- | --- | --- | --- |
| 111 | Guardar dos veces el mismo intercambio | Desactivar guardado tras confirmar el primero | A |
| 112 | No se puede escribir en disco | Conservar el intercambio visible y reportar el error | E |
| 113 | Entrada de cuaderno corrupta | Omitirla y avisar sin borrar el archivo | A |
| 114 | Exportar y cancelar selector | Mantener la sesión y evitar escritura | E |
| 115 | Copiar conversación con adjuntos sensibles | Exportar pregunta y respuesta sin adjuntos originales | A |
| 116 | Nueva consulta con borrador | Pedir confirmación antes de vaciarlo | E |
| 117 | Llegar a 32 intercambios | Indicar cómo conservar la conversación y empezar otra | E |
| 118 | Cambiar proveedor tras haber guardado notas | Conservar las entradas del cuaderno | E |
| 119 | Salir de Cicerón sin guardar un borrador | Definir restauración local con consentimiento | P |
| 120 | Mover perfil a otra máquina | Verificar notas, rutas y reingreso de credenciales | D |

## Accesibilidad y UX

| Caso | Situación | Comportamiento esperado | Estado |
| --- | --- | --- | --- |
| 121 | Descubrir el asistente deshabilitado | Acceso desde General hacia el ajuste correspondiente | E |
| 122 | Activar automático y dictar sobre texto existente | Mantener revisión manual | A |
| 123 | Leer explicación larga | Ampliar, reducir y conservar la respuesta | A |
| 124 | Probar lector de pantalla durante escucha | Verificar anuncios útiles en Narrador y NVDA | D |
| 125 | Usar solo teclado en vista previa de fuentes | Probar orden de foco y quitar selección | D |
| 126 | Usar escala de texto grande | Revisar medidas y evitar controles recortados | D |
| 127 | Cambiar tema con el asistente abierto | Validar contraste y cambio de foco | D |
| 128 | Pulsar controles en ráfaga con un touchpad | Probar focos y estado de detener | D |
| 129 | Usuario no puede usar voz | Mantener escritura, transcripción editable y texto visible | E |
| 130 | Usuario necesita hablar con pausas largas | Probar límites locales/remotos y diseñar pausa configurable | P |

## Interoperabilidad

| Caso | Situación | Comportamiento esperado | Estado |
| --- | --- | --- | --- |
| 131 | Servicio compatible exige otro esquema | Exponer error y documentar contratos admitidos | E |
| 132 | Puente responde versión distinta | Rechazar sin mezclar protocolos | E |
| 133 | Servicio se cambia del escritorio a una compañera | Reusar el núcleo y probar permisos entre procesos | P |
| 134 | Asis Op cambia la empresa activa | Asociar la consulta a la empresa explícita al construir el adaptador | P |
| 135 | Asis Op devuelve propuesta que modifica datos | Mantener confirmación en el servicio ejecutor | P |
| 136 | Reintentar una propuesta ya aceptada | Usar identidad de operación y recibos con idempotencia | P |
| 137 | MCP recibe una exportación elegida | Limitar el recurso al archivo autorizado | E |
| 138 | Conectar selección del navegador | Crear gesto explícito y acceso limitado a pestaña activa | P |
| 139 | Leer selección en una app nativa | Probar capacidades accesibles por aplicación | P |
| 140 | Modo voz en tiempo real pierde conexión | Recuperar el turno y requerir otra invocación. Probar desconexión física durante voz | D |

## Rendimiento y operación prolongada

| Caso | Situación | Comportamiento esperado | Estado |
| --- | --- | --- | --- |
| 141 | Cicerón queda abierto sin interacción | Medir CPU y memoria sin solicitudes ni captura activas | D |
| 142 | Repetir abrir y cerrar cien veces | Medir acumulación de widgets, registros y procesos | D |
| 143 | Transferir un WAV cerca del límite | Medir memoria pico y respuesta del panel | D |
| 144 | Mantener consultas durante varias horas | Medir recuperación tras expiración de credenciales | D |
| 145 | Importar un lote grande en Wi-Fi débil | Verificar que el compositor siga usable tras cancelar | A |
| 146 | Pantalla bloqueada y red vuelve antes del usuario | Probar que no se envíe nada al recuperar sesión | P |
| 147 | Aplicación de voz externa empieza a usar entrada | Probar el aviso y la coexistencia con Teams o Discord | D |
| 148 | Proceso de voz queda colgado | Cancelarlo al vencer el plazo y esperar su salida | E |
| 149 | Sistema pierde o cambia la GPU durante la consulta | Probar que el asistente siga operable sin material | D |
| 150 | Dos procesos compiten por el mismo atajo durante recarga | Verificar transferencia de registro en Windows | D |
