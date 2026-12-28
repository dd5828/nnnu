"use client";

/** 圆环图谱的 3D 自由旋转交互：按住画布拖动（左右绕 Y、上下绕 X），阈值内仍算点击。 */

import {
  useRef,
  useState,
  type MouseEvent as ReactMouseEvent,
  type PointerEvent as ReactPointerEvent,
} from "react";
import { applyDragRotation, IDENTITY_3D, isIdentityRotation, type Mat3 } from "@/lib/graph-3d";

/** 指针移动超过这个像素才算拖动，避免手抖把点击吞掉。 */
export const DRAG_THRESHOLD_PX = 4;

export function useRingRotation() {
  const [rotation, setRotation] = useState<Mat3>(IDENTITY_3D);
  const [dragging, setDragging] = useState(false);
  const svgRef = useRef<SVGSVGElement | null>(null);
  const dragRef = useRef<{
    pointerId: number;
    lastX: number;
    lastY: number;
    startX: number;
    startY: number;
    moved: boolean;
  } | null>(null);
  const suppressClickRef = useRef(false);

  const onPointerDown = (event: ReactPointerEvent<SVGSVGElement>) => {
    if (event.pointerType === "mouse" && event.button !== 0) {
      return;
    }
    suppressClickRef.current = false;
    dragRef.current = {
      pointerId: event.pointerId,
      lastX: event.clientX,
      lastY: event.clientY,
      startX: event.clientX,
      startY: event.clientY,
      moved: false,
    };
  };

  const onPointerMove = (event: ReactPointerEvent<SVGSVGElement>) => {
    const drag = dragRef.current;
    if (!drag || drag.pointerId !== event.pointerId) {
      return;
    }
    if (!drag.moved) {
      const dx = event.clientX - drag.startX;
      const dy = event.clientY - drag.startY;
      if (Math.hypot(dx, dy) < DRAG_THRESHOLD_PX) {
        return;
      }
      drag.moved = true;
      setDragging(true);
      // 移动阈值过了才捕获指针：不然点节点时 click 会被 svg 截走
      svgRef.current?.setPointerCapture(event.pointerId);
    }
    const dx = event.clientX - drag.lastX;
    const dy = event.clientY - drag.lastY;
    drag.lastX = event.clientX;
    drag.lastY = event.clientY;
    if (dx || dy) {
      setRotation((prev) => applyDragRotation(prev, dx, dy));
    }
  };

  const finishDrag = (event: ReactPointerEvent<SVGSVGElement>) => {
    const drag = dragRef.current;
    if (!drag || drag.pointerId !== event.pointerId) {
      return;
    }
    dragRef.current = null;
    setDragging(false);
    if (svgRef.current?.hasPointerCapture(event.pointerId)) {
      svgRef.current.releasePointerCapture(event.pointerId);
    }
    if (drag.moved) {
      // 拖动结束时浏览器还会补一个 click；截住这一次，别误触节点展开
      suppressClickRef.current = true;
      window.setTimeout(() => {
        suppressClickRef.current = false;
      }, 0);
    }
  };

  const onClickCapture = (
    event: ReactPointerEvent<SVGSVGElement> | ReactMouseEvent<SVGSVGElement>
  ) => {
    if (suppressClickRef.current) {
      event.preventDefault();
      event.stopPropagation();
      suppressClickRef.current = false;
    }
  };

  return {
    rotation,
    dragging,
    isRotated: !isIdentityRotation(rotation),
    reset: () => setRotation(IDENTITY_3D),
    svgProps: {
      ref: svgRef,
      onPointerDown,
      onPointerMove,
      onPointerUp: finishDrag,
      onPointerCancel: finishDrag,
      onClickCapture,
    },
  };
}
