"""
Bot de Discord para el avatar: escucha el canal de voz, transcribe a cada
persona por separado (faster-whisper, local) y se lo pasa al avatar CON EL
NOMBRE de quien habló.

Comandos:  /unirse   /salir   /resumen   /guardar   /limpiar
- Escucha activa: lo que oye va al avatar como contexto (no responde solo).
- /resumen: el avatar resume lo que se habló, diciendo quién dijo qué.
- /limpiar: borra la transcripción acumulada.
"""
import plataforma
import asyncio
import os
import socket

import discord
from dotenv import load_dotenv
from faster_whisper import WhisperModel

load_dotenv()
TOKEN = os.getenv("DISCORD_TOKEN")
RUTA_SOCKET = plataforma.tmp("avatar-opencode")   # socket del avatar (NOMBRE en avatar.py)
# Solo este usuario puede dar comandos y ser escuchado (opcional, en el .env)
DUENO_ID = int(os.getenv("DUENO_ID", "0"))
# 1 = transcribe a todos los del canal; los comandos siguen siendo solo del dueño (en el .env)
ESCUCHAR_A_TODOS = os.getenv("ESCUCHAR_A_TODOS", "0") == "1"
# Nombres opcionales por ID, en el .env:  NOMBRES=123456=Ana,789012=Luis
NOMBRES = dict(
    p.split("=", 1) for p in os.getenv("NOMBRES", "").split(",") if "=" in p
)
SEGUNDOS_POR_TROZO = 8          # cada cuántos segundos se procesa el audio
IDIOMA = "es"                   # idioma que hablan en el canal
MODELO_WHISPER = "small"        # "base" es más rápido, "medium" más preciso

modelo = WhisperModel(MODELO_WHISPER, device="auto", compute_type="int8")
bot = discord.Bot()
activos = {}                    # guild_id -> True mientras esté escuchando


def mandar_al_avatar(mensaje: str):
    """Envía una orden de una línea al socket local del avatar."""
    mensaje = mensaje.replace("\n", " ")
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.connect(RUTA_SOCKET)
            s.sendall(mensaje.encode())
    except OSError as e:
        print("[discord] no pude hablar con el avatar:", e)


def transcribir(archivo) -> str:
    segmentos, _ = modelo.transcribe(archivo, language=IDIOMA, vad_filter=True)
    return " ".join(s.text.strip() for s in segmentos).strip()


async def al_terminar_trozo(sink: discord.sinks.WaveSink, canal):
    # sink.audio_data tiene un audio por cada usuario que habló
    for user_id, audio in sink.audio_data.items():
        if DUENO_ID and not ESCUCHAR_A_TODOS and user_id != DUENO_ID:
            continue
        audio.file.seek(0)
        texto = await asyncio.to_thread(transcribir, audio.file)
        if not texto:
            continue
        miembro = canal.guild.get_member(user_id)
        if miembro is None:
            try:
                miembro = await bot.fetch_user(user_id)
            except discord.HTTPException:
                miembro = None
        nombre = NOMBRES.get(str(user_id)) or (
            miembro.display_name if miembro else str(user_id)
        )
        print(f"[discord] {nombre}: {texto}")
        await asyncio.to_thread(mandar_al_avatar, f"oir:{nombre}: {texto}")


async def ciclo_de_escucha(vc: discord.VoiceClient, canal):
    gid = vc.guild.id
    while activos.get(gid) and vc.is_connected():
        vc.start_recording(discord.sinks.WaveSink(), al_terminar_trozo, canal)
        await asyncio.sleep(SEGUNDOS_POR_TROZO)
        if vc.recording:
            vc.stop_recording()
        await asyncio.sleep(0.3)


def es_dueno(ctx: discord.ApplicationContext) -> bool:
    return not DUENO_ID or ctx.author.id == DUENO_ID


@bot.slash_command(name="unirse", description="El avatar entra a tu canal de voz")
async def unirse(ctx: discord.ApplicationContext):
    if not es_dueno(ctx):
        return await ctx.respond("Solo el dueño puede usar este comando.", ephemeral=True)
    if not ctx.author.voice:
        return await ctx.respond("Primero entra a un canal de voz.", ephemeral=True)
    await ctx.defer()
    vc = await ctx.author.voice.channel.connect()
    activos[ctx.guild.id] = True
    await ctx.respond("Listo, estoy escuchando el canal de voz.")
    bot.loop.create_task(ciclo_de_escucha(vc, ctx.channel))


@bot.slash_command(name="salir", description="El avatar sale del canal de voz")
async def salir(ctx: discord.ApplicationContext):
    if not es_dueno(ctx):
        return await ctx.respond("Solo el dueño puede usar este comando.", ephemeral=True)
    await ctx.defer()
    activos[ctx.guild.id] = False
    if ctx.voice_client:
        await ctx.voice_client.disconnect()
    await ctx.respond("Salí del canal de voz.")


@bot.slash_command(name="resumen", description="El avatar resume lo que se habló")
async def resumen(ctx: discord.ApplicationContext):
    if not es_dueno(ctx):
        return await ctx.respond("Solo el dueño puede usar este comando.", ephemeral=True)
    await ctx.defer()
    await asyncio.to_thread(mandar_al_avatar, "resumen")
    await ctx.respond("Le pedí al avatar que resuma lo que se habló.")


@bot.slash_command(name="guardar", description="Guarda ahora la transcripción en la memoria a largo plazo")
async def guardar(ctx: discord.ApplicationContext):
    if not es_dueno(ctx):
        return await ctx.respond("Solo el dueño puede usar este comando.", ephemeral=True)
    await ctx.defer()
    await asyncio.to_thread(mandar_al_avatar, "guardar")
    await ctx.respond("Guardé la transcripción en la memoria a largo plazo.")


@bot.slash_command(name="limpiar", description="Borra la transcripción acumulada")
async def limpiar(ctx: discord.ApplicationContext):
    if not es_dueno(ctx):
        return await ctx.respond("Solo el dueño puede usar este comando.", ephemeral=True)
    await ctx.defer()
    await asyncio.to_thread(mandar_al_avatar, "limpiar")
    await ctx.respond("Transcripción borrada.")


@bot.event
async def on_ready():
    print(f"Bot conectado como {bot.user}")


bot.run(TOKEN)
