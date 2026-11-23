<div align="center">
  <img src="assets/ciceron.png" width="96" alt="Busto de Cicerón">
  <h1>Cicerón</h1>
  <p>Una barra lateral para Windows con tus aplicaciones, herramientas de enfoque y efectos de escritorio.</p>
  <p><a href="#instalar-en-windows">Instalar</a> · <a href="docs/proyecto/README.md">Visión e historia</a> · <a href="DESARROLLO.md">Desarrollo</a></p>
</div>

## Instalar en Windows

1. Descarga o clona este repositorio.
2. Ejecuta `Instalar.bat`. La primera instalación puede necesitar Internet para preparar Python y sus dependencias.
3. Abre Cicerón con `Abrir Ciceron.bat` o desde el menú Inicio.

Cicerón guarda la configuración, las miniapps y los datos personales en `Aplicacion\datos\`. La guía de instalación explica cómo actualizar, mover la carpeta o recuperar una versión anterior. [Instalación y mantenimiento](INSTALL.md)

## Qué puedes hacer

Acerca el puntero a la pestaña del borde derecho para desplegar la barra. El engranaje abre **General**, donde están tus aplicaciones y las herramientas de Cicerón.

| Herramienta | Para qué sirve |
| --- | --- |
| **Miniapps** | Instala Happy Birthday desde **Apps incluidas** o elige un `.zip` o `.ciceron` desde **Importar app**. |
| **Timer** | Configura una cuenta atrás y sus avisos desde la barra lateral. |
| **Pausa Feed** | Activa, pausa y ajusta el bloqueo de la extensión del navegador. |
| **Efectos de escritorio** | Activa la burbuja Liquid Glass o las partículas. |

El menú **···** de cada miniapp permite exportarla o desinstalarla. [Guía de uso](LEEME.txt) · [Miniapps y datos](docs/paquetes-ciceron.md)

<p align="center">
  <img src="assets/readme/liquid-glass-bubble.png" width="720" alt="La burbuja de Cicerón refracta un fondo de prueba con OpenGL">
</p>

## El proyecto

El cuaderno del proyecto reúne la visión de Cicerón, las ideas por explorar y la bitácora de su desarrollo. Allí puedes guardar una explicación de diseño o añadir referencias para quien continúe el trabajo. [Visión e historia de Cicerón](docs/proyecto/README.md)

## Desarrollo

Ejecuta `scripts\Ejecutar en desarrollo.bat` para probar los cambios con un perfil separado. El centro usa Python 3.12 a 3.14 y PySide6. [Desarrollo y pruebas](DESARROLLO.md) · [Integración del navegador](navegador/ESTADO.md)

Si vas a cambiar el código, lee primero la guía de trabajo del repositorio. [Guía para agentes](AGENTS.md)
