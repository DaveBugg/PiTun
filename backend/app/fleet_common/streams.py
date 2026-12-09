import asyncio


async def pipe(read, write):
    while data := await read():
        await write(data)


async def until_first(*operations):
    tasks = [asyncio.create_task(op) for op in operations]
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


def tcp_io(reader, writer):
    async def read():
        return await reader.read(32768)

    async def write(data):
        writer.write(data)
        await writer.drain()
    return read, write
