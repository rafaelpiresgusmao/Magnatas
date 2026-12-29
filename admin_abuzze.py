"""Comandos e entrada do painel administrativo."""

import discord
from discord import app_commands


async def defer_interaction(interaction: discord.Interaction):
    if interaction.response.is_done():
        return

    try:
        await interaction.response.defer(ephemeral=True)
    except discord.HTTPException as error:
        if error.code != 40060:
            raise


def setup(bot, only_bot_owner, panel_manager_view):
    @bot.tree.command(
        name="ticket-painel",
        description="Abre o painel administrativo dos tickets"
    )
    @app_commands.check(only_bot_owner)
    async def painel_admin(interaction: discord.Interaction):
        await interaction.response.send_message(
            content="Use o menu para selecionar um painel ou crie um novo:",
            embed=discord.Embed(
                title="🎫 Gerenciador de painéis de tickets",
                description="Selecione um painel abaixo para editar ou crie um novo.",
                color=0x5865F2
            ),
            view=panel_manager_view(),
            ephemeral=True
        )

    @bot.tree.command(
        name="clear",
        description="Apaga uma quantidade de mensagens ou limpa todo o canal"
    )
    @app_commands.describe(
        quantidade="Quantidade de mensagens para apagar, de 1 a 100",
        inteiro="Marque True para apagar todas as mensagens do canal"
    )
    @app_commands.check(only_bot_owner)
    async def clear(
        interaction: discord.Interaction,
        quantidade: app_commands.Range[int, 1, 100] | None = None,
        inteiro: bool = False
    ):
        if not isinstance(interaction.channel, discord.TextChannel):
            await interaction.response.send_message(
                "Este comando só pode ser usado em um canal de texto.",
                ephemeral=True
            )
            return

        if quantidade is None and not inteiro:
            await interaction.response.send_message(
                "Informe uma quantidade ou marque **inteiro** como True.",
                ephemeral=True
            )
            return

        await defer_interaction(interaction)
        try:
            deleted_messages = await interaction.channel.purge(
                limit=None if inteiro else quantidade,
                bulk=True
            )
        except discord.Forbidden:
            await interaction.edit_original_response(
                content="Não tenho permissão para gerenciar mensagens neste canal."
            )
            return
        except discord.HTTPException:
            await interaction.edit_original_response(
                content="O Discord recusou a limpeza. Tente novamente em alguns segundos."
            )
            return

        scope = "todo o canal" if inteiro else f"{quantidade} mensagem(ns)"
        await interaction.edit_original_response(
            content=f"Limpeza concluída: **{len(deleted_messages)}** mensagem(ns) removida(s) de {scope}."
        )

    return painel_admin
