"""WebSocket 事件推送。"""

import asyncio
import json

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

router = APIRouter()


@router.websocket("/ws/events")
async def ws_global_events(websocket: WebSocket):
    await websocket.accept()
    event_bus = websocket.app.state.event_bus
    try:
        async for event in event_bus.subscribe():
            await websocket.send_json(event)
    except WebSocketDisconnect:
        pass


@router.websocket("/ws/events/{stream_id}")
async def ws_stream_events(websocket: WebSocket, stream_id: str):
    await websocket.accept()
    event_bus = websocket.app.state.event_bus
    try:
        async for event in event_bus.subscribe(stream_id=stream_id):
            await websocket.send_json(event)
    except WebSocketDisconnect:
        pass