<div align="center">
  <img src="assets/ciceron.png" width="96" alt="Busto de Cicerón">
  <h1>Cicerón</h1>
  <p>Una barra lateral para Windows con tus aplicaciones, recordatorios, herramientas de enfoque y un asistente de texto y voz.</p>
  <p><a href="#instalar">Instalar en Windows</a></p>
</div>

## Asistente de voz y chat

| Voz en directo | Chat escrito |
| --- | --- |
| ![Burbuja del asistente sobre unos apuntes mientras se pide un recordatorio por voz](assets/readme/ui/asistente-voz.gif) | ![Chat de Cicerón con una explicación y una fórmula de la hipótesis de Riemann](assets/readme/ui/asistente-chat.png) |
| La burbuja refracta el fondo y reacciona al audio. La franja superior muestra lo que dices y la respuesta. | Escribe o dicta, adjunta archivos y pídele al asistente que gestione tus recordatorios. |

## Barra y ventanas

Desde el borde derecho puedes abrir tus herramientas. **Mis aplicaciones** reúne las integradas, los programas vinculados y las miniapps que importes.

| Mis aplicaciones | Timer y bloqueo web |
| --- | --- |
| ![Ventana Mis aplicaciones con Timer, Asistente, Navegador, Gadgets y Agenda](assets/readme/ui/general-v2.png) | ![Timer con objetivo, fecha, avisos de distracción y controles de inicio](assets/readme/ui/timer-v2.png)<br>![Pausa Feed activada en el panel Bloqueo web](assets/readme/ui/bloqueo-web.png) |

<p align="center">
  <img src="assets/readme/ui/barra-clara-oscura.png" width="360" alt="Barra lateral completa en claro y oscuro, con Asistente, Timer, Navegador, Notas, Gadgets, Agenda y Ajustes">
</p>

## Instalar

1. Descarga el repositorio desde **Code → Download ZIP** en GitHub y extrae la carpeta completa.
2. Ejecuta **Instalar.bat** desde la carpeta extraída. La primera instalación puede requerir Internet para preparar el entorno local.
3. Busca **Cicerón** en el menú Inicio o abre **Abrir Ciceron.bat**. Acerca el puntero al borde derecho para desplegar la barra. También puedes abrir el centro desde el icono junto al reloj de Windows.

Si vas a compartirlo, envía el enlace al repositorio para que la otra persona instale su propia copia con un perfil nuevo. [Guía de instalación, actualización y recuperación](INSTALL.md)

## Qué incluye

| Herramienta | Qué puedes hacer |
| --- | --- |
| **Agenda y Timer** | Programa recordatorios, recibe avisos y configura cuentas atrás. |
| **Asistente** | Pregunta por texto o voz y gestiona recordatorios. Actívalo en Ajustes y configura el proveedor en Conexiones. |
| **Aplicaciones** | Vincula programas o importa miniapps en formato `.ciceron` o `.zip`. |
| **Pausa Feed** | Controla el bloqueo en Chrome, Edge y Brave mediante la extensión opcional. |
| **Gadgets** | Activa la burbuja Liquid Glass, las partículas o la estela de agua. |

## Datos y desinstalación

La configuración, los recordatorios y los datos de las miniapps se guardan en `Aplicacion\datos\`. **Desinstalar.bat** retira el lanzador y las integraciones de Cicerón y conserva esos datos. Si cargaste la extensión, también puedes retirarla desde el navegador.

Las consultas al asistente remoto se envían al proveedor que configures y pueden consumir saldo. [Configuración del asistente y uso de datos](docs/proyecto/asistente-ia.md) · [Guía de uso](LEEME.txt)

## Desarrollo

`scripts\Ejecutar en desarrollo.bat` abre un perfil separado. [Desarrollo y pruebas](DESARROLLO.md) · [Miniapps](docs/paquetes-ciceron.md) · [Visión e historia](docs/proyecto/README.md)
