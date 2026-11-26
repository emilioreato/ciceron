# Variantes del gesto de despliegue

![Rebaje curvo afinado, en claro y oscuro](barra-despliegue-actual.png)

El rebaje actual retoma la mueca del primer diseño, con menos altura y una sola curva continua. En oscuro, el brillo del labio superior y la sombra interior se pintan en la misma forma.

## Comparativa original

![Rebaje anterior, compacto recortado y flecha hacia abajo en modo claro y oscuro](barra-despliegue.png)

| Diseño | Geometría y acabado |
| --- | --- |
| Rebaje curvo anterior | Mueca dibujada con curvas Bézier. La zona del gesto añadía 13 px lógicos a la barra plegada. Conserva más altura y una sensación de profundidad más marcada. |
| Rebaje compacto recortado | Toma los últimos 5 px del contorno interior de la cápsula, con 8 px de separación del borde a tamaño normal. La línea adicional hacía que el rebaje pareciera cortado en modo oscuro. |
| Flecha hacia abajo | Reconstrucción del chevrón original en el lugar del gesto. Traza los puntos `(10, 14)`, `(16, 20)` y `(22, 14)` sobre una cuadrícula de 32 px. |

Estas variantes se refieren al modo **Gesto · debajo de Ajustes**. Al desplegarse, la primera app ocupa el lugar del indicador. El grupo se repliega al retirar el puntero.
