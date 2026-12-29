"""Fluxo de abertura, revisão e publicação de parcerias."""

import asyncio
import json
import logging
import os
import re

import discord
from discord import app_commands

DATA_FILE = "partnerships.json"
LOGGER = logging.getLogger(__name__)
PARTNERSHIP_LOCKS = {}


def load_data():
    if not os.path.exists(DATA_FILE):
        return {"guilds": {}, "tickets": {}}
    with open(DATA_FILE, "r", encoding="utf-8") as file:
        data = json.load(file)
    if not isinstance(data, dict):
        raise ValueError(f"{DATA_FILE} precisa conter um objeto JSON.")
    data.setdefault("guilds", {})
    data.setdefault("tickets", {})
    return data


DATA = load_data()


def save_data():
    with open(DATA_FILE, "w", encoding="utf-8") as file:
        json.dump(DATA, file, ensure_ascii=False, indent=2)


def guild_config(guild_id):
    return DATA["guilds"].get(str(guild_id))


def ticket_data(channel_id):
    return DATA["tickets"].get(str(channel_id))


def is_image_attachment(attachment):
    if attachment.content_type and attachment.content_type.startswith("image/"):
        return True
    return attachment.filename.lower().endswith((".png", ".jpg", ".jpeg", ".gif", ".webp"))


def is_partnership_staff(member, config):
    if not isinstance(member, discord.Member):
        return False
    if member.guild_permissions.administrator or member.guild_permissions.manage_guild:
        return True
    staff_role_id = config.get("staff_role_id")
    return any(role.id == staff_role_id for role in member.roles)


async def close_partnership_ticket(channel, reason):
    await channel.delete(reason=reason)
    DATA["tickets"].pop(str(channel.id), None)
    save_data()


class PartnerStartButton(discord.ui.Button):
    def __init__(self):
        super().__init__(
            label="Iniciar Parceria",
            style=discord.ButtonStyle.success,
            emoji="🤝",
            custom_id="partnership:start",
        )

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        guild = interaction.guild
        if guild is None:
            await interaction.followup.send(
                "Este painel só funciona dentro de um servidor.",
                ephemeral=True,
            )
            return

        config = guild_config(guild.id)
        if config is None:
            await interaction.followup.send(
                "O sistema de parcerias ainda não foi configurado.",
                ephemeral=True,
            )
            return

        if not isinstance(interaction.user, discord.Member):
            await interaction.followup.send(
                "Não consegui localizar sua conta como membro deste servidor.",
                ephemeral=True,
            )
            return

        lock_key = (guild.id, interaction.user.id)
        lock = PARTNERSHIP_LOCKS.setdefault(lock_key, asyncio.Lock())
        async with lock:
            for channel_id, ticket in list(DATA["tickets"].items()):
                if (
                    ticket.get("guild_id") == guild.id
                    and ticket.get("user_id") == interaction.user.id
                    and ticket.get("phase") != "closed"
                ):
                    existing = guild.get_channel(int(channel_id))
                    if existing is not None:
                        await interaction.followup.send(
                            f"Você já tem uma parceria em andamento: {existing.mention}",
                            ephemeral=True,
                        )
                        return
                    DATA["tickets"].pop(channel_id, None)

            category = guild.get_channel(config["ticket_category_id"])
            staff_role = guild.get_role(config["staff_role_id"])
            if not isinstance(category, discord.CategoryChannel) or staff_role is None:
                await interaction.followup.send(
                    "A categoria ou o cargo de staff configurado não está mais disponível.",
                    ephemeral=True,
                )
                return

            bot_member = guild.me
            if bot_member is None:
                await interaction.followup.send(
                    "Não consegui localizar o bot neste servidor.",
                    ephemeral=True,
                )
                return

            safe_name = re.sub(r"[^a-zA-Z0-9-]", "-", interaction.user.name.lower())
            channel_name = f"parceria-{safe_name[:60]}-{interaction.user.id}"
            overwrites = {
                guild.default_role: discord.PermissionOverwrite(view_channel=False),
                interaction.user: discord.PermissionOverwrite(
                    view_channel=True,
                    send_messages=True,
                    read_message_history=True,
                    attach_files=True,
                ),
                staff_role: discord.PermissionOverwrite(
                    view_channel=True,
                    send_messages=True,
                    read_message_history=True,
                    attach_files=True,
                ),
                bot_member: discord.PermissionOverwrite(
                    view_channel=True,
                    send_messages=True,
                    read_message_history=True,
                    manage_channels=True,
                    attach_files=True,
                ),
            }
            try:
                channel = await guild.create_text_channel(
                    channel_name,
                    category=category,
                    overwrites=overwrites,
                    topic=f"Parceria | Dono: {interaction.user.id}",
                )
            except discord.HTTPException:
                LOGGER.exception("Falha ao criar o ticket de parceria.")
                await interaction.followup.send(
                    "Não consegui criar o ticket. Verifique as permissões do bot e tente novamente.",
                    ephemeral=True,
                )
                return
            DATA["tickets"][str(channel.id)] = {
                "guild_id": guild.id,
                "user_id": interaction.user.id,
                "phase": "submitting_ad",
                "partner_text": "",
            }
            save_data()

        promo_embed = discord.Embed(
            title="Texto da nossa divulgação",
            description=config["promotion_text"],
            color=discord.Color.blurple(),
        )
        await channel.send(
            content=(
                f"Olá, {interaction.user.mention}! Copie o texto abaixo e publique-o "
                "no seu servidor. Depois, envie o texto de divulgação do seu servidor."
            ),
            embed=promo_embed,
            view=PartnerTextView(),
        )
        await interaction.followup.send(
            f"Seu atendimento foi aberto: {channel.mention}",
            ephemeral=True,
        )


class PartnerPanelView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(PartnerStartButton())

    async def on_error(
        self,
        interaction: discord.Interaction,
        error: Exception,
        item: discord.ui.Item,
    ):
        LOGGER.error(
            "Falha no botão persistente de parcerias (item %s, servidor %s, interação %s).",
            item.custom_id,
            interaction.guild_id,
            interaction.id,
            exc_info=(type(error), error, error.__traceback__),
        )
        try:
            if interaction.response.is_done():
                await interaction.followup.send(
                    "Ocorreu um erro ao iniciar a parceria. Avise um administrador.",
                    ephemeral=True,
                )
            else:
                await interaction.response.send_message(
                    "Ocorreu um erro ao iniciar a parceria. Avise um administrador.",
                    ephemeral=True,
                )
        except discord.HTTPException:
            LOGGER.exception(
                "Não foi possível responder à interação de parceria %s.",
                interaction.id,
            )


class PartnerCopyTextButton(discord.ui.Button):
    def __init__(self):
        super().__init__(
            label="Copiar texto",
            style=discord.ButtonStyle.secondary,
            emoji="📋",
            custom_id="partnership:copy_text",
        )

    async def callback(self, interaction: discord.Interaction):
        if interaction.guild is None:
            await interaction.response.send_message(
                "Este botão só funciona dentro de um servidor.",
                ephemeral=True,
            )
            return

        config = guild_config(interaction.guild.id)
        if config is None:
            await interaction.response.send_message(
                "O texto de divulgação não está configurado.",
                ephemeral=True,
            )
            return

        embed = discord.Embed(
            title="Texto pronto para copiar",
            description=config["promotion_text"],
            color=discord.Color.blurple(),
        )
        await interaction.response.send_message(
            "Selecione e copie o texto abaixo. O Discord não permite que o bot copie "
            "diretamente para a área de transferência.",
            embed=embed,
            ephemeral=True,
        )


class PartnerSubmitTextButton(discord.ui.Button):
    def __init__(self):
        super().__init__(
            label="Enviar meu texto",
            style=discord.ButtonStyle.primary,
            custom_id="partnership:submit_text",
        )

    async def callback(self, interaction: discord.Interaction):
        state = ticket_data(interaction.channel_id)
        if (
            state is None
            or state.get("phase") != "submitting_ad"
            or state.get("user_id") != interaction.user.id
        ):
            await interaction.response.send_message(
                "Este botão não pertence a um atendimento seu ativo.",
                ephemeral=True,
            )
            return
        await interaction.response.send_modal(PartnerTextModal())


class PartnerTextView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(PartnerCopyTextButton())
        self.add_item(PartnerSubmitTextButton())


class PartnerTextModal(discord.ui.Modal, title="Texto da sua divulgação"):
    partner_text = discord.ui.TextInput(
        label="Cole o texto que deseja divulgar",
        style=discord.TextStyle.paragraph,
        max_length=1800,
    )

    async def on_submit(self, interaction: discord.Interaction):
        state = ticket_data(interaction.channel_id)
        if (
            state is None
            or state.get("phase") != "submitting_ad"
            or state.get("user_id") != interaction.user.id
        ):
            await interaction.response.send_message(
                "Este atendimento não está mais aceitando textos.",
                ephemeral=True,
            )
            return

        text = str(self.partner_text.value).strip()
        if not text:
            await interaction.response.send_message(
                "O texto da divulgação não pode ficar vazio.",
                ephemeral=True,
            )
            return

        state["partner_text"] = text
        state["phase"] = "awaiting_post"
        save_data()
        partner_embed = discord.Embed(
            title="Texto da sua divulgação",
            description=text,
            color=discord.Color.green(),
        )
        await interaction.response.send_message(
            "Confira o texto abaixo. Publique-o no seu servidor e, quando terminar, "
            "clique em **Já enviei nossa divulgação**.",
            embed=partner_embed,
            view=PartnerPostedView(),
        )


class PartnerPostedButton(discord.ui.Button):
    def __init__(self):
        super().__init__(
            label="Já enviei nossa divulgação",
            style=discord.ButtonStyle.success,
            custom_id="partnership:posted",
        )

    async def callback(self, interaction: discord.Interaction):
        state = ticket_data(interaction.channel_id)
        if (
            state is None
            or state.get("phase") != "awaiting_post"
            or state.get("user_id") != interaction.user.id
        ):
            await interaction.response.send_message(
                "Este atendimento não está aguardando esta confirmação.",
                ephemeral=True,
            )
            return
        state["phase"] = "awaiting_proof"
        save_data()
        await interaction.response.send_message(
            "Agora envie aqui uma **imagem** mostrando que o texto da nossa divulgação "
            "foi publicado no seu servidor.",
        )


class PartnerPostedView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(PartnerPostedButton())


class PartnerReviewButton(discord.ui.Button):
    def __init__(self, approved):
        self.approved = approved
        super().__init__(
            label="Aprovar" if approved else "Recusar",
            style=discord.ButtonStyle.success if approved else discord.ButtonStyle.danger,
            custom_id=f"partnership:review:{'approve' if approved else 'reject'}",
        )

    async def callback(self, interaction: discord.Interaction):
        channel = interaction.channel
        state = ticket_data(interaction.channel_id)
        if interaction.guild is None or not isinstance(channel, discord.TextChannel):
            await interaction.response.send_message(
                "Esta ação só funciona dentro do ticket.",
                ephemeral=True,
            )
            return

        config = guild_config(interaction.guild.id)
        if config is None or not is_partnership_staff(interaction.user, config):
            await interaction.response.send_message(
                "Somente a equipe de parcerias pode analisar este atendimento.",
                ephemeral=True,
            )
            return
        if state is None or state.get("phase") != "awaiting_review":
            await interaction.response.send_message(
                "Este atendimento já foi analisado ou não está aguardando revisão.",
                ephemeral=True,
            )
            return
        if not self.approved:
            state["phase"] = "closing"
            save_data()
            await interaction.response.defer(ephemeral=True)
            try:
                await close_partnership_ticket(channel, "Parceria recusada pela equipe.")
            except discord.HTTPException:
                state["phase"] = "awaiting_review"
                save_data()
                LOGGER.exception("Falha ao fechar um ticket de parceria recusado.")
                await interaction.followup.send(
                    "A parceria foi recusada, mas não consegui fechar o ticket. "
                    "Verifique as permissões do bot.",
                    ephemeral=True,
                )
                return
            await interaction.followup.send(
                "Parceria recusada e atendimento encerrado.",
                ephemeral=True,
            )
            return

        destination = interaction.guild.get_channel(config["publication_channel_id"])
        if not isinstance(destination, discord.TextChannel):
            await interaction.response.send_message(
                "O canal de divulgação configurado não está mais disponível. "
                "Atualize-o com `/parcerias configurar`.",
                ephemeral=True,
            )
            return

        ping_type = config.get("ping_type", "none")
        ping_content = None
        ping_mentions = discord.AllowedMentions.none()
        bot_member = interaction.guild.me
        can_mention_everyone = (
            bot_member is not None
            and destination.permissions_for(bot_member).mention_everyone
        )
        if ping_type in ("everyone", "here"):
            if not can_mention_everyone:
                await interaction.response.send_message(
                    "O bot precisa da permissão **Mencionar @everyone, @here e todos os cargos** "
                    "para usar o ping configurado.",
                    ephemeral=True,
                )
                return
            ping = "@everyone" if ping_type == "everyone" else "@here"
            ping_content = f"{ping} 🤝 Nova parceria! Confira a divulgação abaixo:"
            ping_mentions = discord.AllowedMentions(
                everyone=True,
                users=False,
                roles=False,
            )
        elif ping_type == "role":
            role_id = config.get("ping_role_id")
            ping_role = interaction.guild.get_role(role_id) if role_id else None
            if ping_role is None:
                await interaction.response.send_message(
                    "O cargo de ping configurado não existe mais. Atualize `/parcerias configurar`.",
                    ephemeral=True,
                )
                return
            if ping_role.is_default():
                await interaction.response.send_message(
                    "Use a opção @everyone para mencionar todos, não selecione o cargo padrão.",
                    ephemeral=True,
                )
                return
            if not ping_role.mentionable and not can_mention_everyone:
                await interaction.response.send_message(
                    "O cargo de ping não pode ser mencionado pelo bot. "
                    "Ative **Mencionável** no cargo ou dê ao bot a permissão "
                    "**Mencionar @everyone, @here e todos os cargos**.",
                    ephemeral=True,
                )
                return
            ping_content = f"{ping_role.mention} 🤝 Nova parceria! Confira a divulgação abaixo:"
            ping_mentions = discord.AllowedMentions(
                everyone=False,
                users=False,
                roles=[ping_role],
            )

        state["phase"] = "publishing"
        save_data()
        await interaction.response.defer(ephemeral=True)
        try:
            if ping_content and not state.get("ping_sent"):
                await destination.send(
                    ping_content,
                    allowed_mentions=ping_mentions,
                )
                state["ping_sent"] = True
                save_data()
            await destination.send(
                state["partner_text"],
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except discord.HTTPException:
            state["phase"] = "awaiting_review"
            save_data()
            LOGGER.exception("Falha ao publicar a divulgação aprovada.")
            await interaction.followup.send(
                "Não consegui publicar o texto. Verifique as permissões do bot e tente novamente.",
                ephemeral=True,
            )
            return

        state["phase"] = "published"
        save_data()
        await interaction.followup.send(
            f"Parceria aprovada e publicada em {destination.mention}. O atendimento será encerrado.",
            ephemeral=True,
        )
        try:
            await close_partnership_ticket(channel, "Parceria aprovada e publicada.")
        except discord.HTTPException:
            LOGGER.exception("A parceria foi publicada, mas o ticket não pôde ser fechado.")
            await interaction.followup.send(
                "A divulgação foi publicada, mas não consegui fechar o ticket. "
                "Verifique as permissões do bot.",
                ephemeral=True,
            )


class PartnerReviewView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(PartnerReviewButton(approved=True))
        self.add_item(PartnerReviewButton(approved=False))


class PartnershipCommands(app_commands.Group):
    def __init__(self):
        super().__init__(name="parcerias", description="Configuração e painel de parcerias")

    @app_commands.command(name="configurar", description="Configura o fluxo de parcerias")
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.describe(
        canal_divulgacao="Canal onde as parcerias aprovadas serão publicadas",
        equipe="Cargo da equipe que revisará os comprovantes",
        categoria_ticket="Categoria onde os atendimentos serão criados",
        texto_divulgacao="Texto que o parceiro deverá publicar no servidor dele",
        tipo_ping="Quem será notificado quando uma parceria for aprovada",
        cargo_ping="Cargo a mencionar quando o tipo de ping for Cargo",
    )
    @app_commands.choices(
        tipo_ping=[
            app_commands.Choice(name="Nenhum", value="none"),
            app_commands.Choice(name="@everyone", value="everyone"),
            app_commands.Choice(name="@here", value="here"),
            app_commands.Choice(name="Cargo", value="role"),
        ]
    )
    async def configurar(
        self,
        interaction: discord.Interaction,
        canal_divulgacao: discord.TextChannel,
        equipe: discord.Role,
        categoria_ticket: discord.CategoryChannel,
        texto_divulgacao: str,
        tipo_ping: app_commands.Choice[str],
        cargo_ping: discord.Role | None = None,
    ):
        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message(
                "Este comando só pode ser usado dentro de um servidor.",
                ephemeral=True,
            )
            return
        promotion_text = texto_divulgacao.strip()
        if not promotion_text:
            await interaction.response.send_message(
                "O texto da nossa divulgação não pode ficar vazio.",
                ephemeral=True,
            )
            return
        if len(promotion_text) > 4000:
            await interaction.response.send_message(
                "O texto da nossa divulgação pode ter no máximo 4.000 caracteres.",
                ephemeral=True,
            )
            return

        ping_type = tipo_ping.value
        ping_role_id = None
        bot_member = guild.me
        can_mention_everyone = (
            bot_member is not None
            and canal_divulgacao.permissions_for(bot_member).mention_everyone
        )
        if ping_type == "role":
            if cargo_ping is None:
                await interaction.response.send_message(
                    "Selecione o cargo que será mencionado.",
                    ephemeral=True,
                )
                return
            if cargo_ping.is_default():
                await interaction.response.send_message(
                    "Use a opção @everyone para mencionar todos, não selecione o cargo padrão.",
                    ephemeral=True,
                )
                return
            if not cargo_ping.mentionable and not can_mention_everyone:
                await interaction.response.send_message(
                    "Para mencionar esse cargo, ative **Mencionável** nele ou dê ao bot "
                    "a permissão **Mencionar @everyone, @here e todos os cargos**.",
                    ephemeral=True,
                )
                return
            ping_role_id = cargo_ping.id
        elif cargo_ping is not None:
            await interaction.response.send_message(
                "O campo de cargo só deve ser preenchido quando o tipo de ping for Cargo.",
                ephemeral=True,
            )
            return
        elif ping_type in ("everyone", "here") and not can_mention_everyone:
            await interaction.response.send_message(
                "O bot precisa da permissão **Mencionar @everyone, @here e todos os cargos** "
                "para usar esse ping.",
                ephemeral=True,
            )
            return

        DATA["guilds"][str(guild.id)] = {
            "publication_channel_id": canal_divulgacao.id,
            "staff_role_id": equipe.id,
            "ticket_category_id": categoria_ticket.id,
            "promotion_text": promotion_text,
            "ping_type": ping_type,
            "ping_role_id": ping_role_id,
        }
        save_data()
        await interaction.response.send_message(
            "Configuração de parcerias salva. Use `/parcerias painel` no canal em que "
            "deseja publicar o botão de abertura.",
            ephemeral=True,
        )

    @app_commands.command(name="painel", description="Publica o botão Iniciar Parceria")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def painel(self, interaction: discord.Interaction):
        if interaction.guild is None or guild_config(interaction.guild.id) is None:
            await interaction.response.send_message(
                "Configure primeiro o sistema com `/parcerias configurar`.",
                ephemeral=True,
            )
            return
        if not isinstance(interaction.channel, discord.TextChannel):
            await interaction.response.send_message(
                "Use este comando em um canal de texto do servidor.",
                ephemeral=True,
            )
            return

        embed = discord.Embed(
            title="🤝 Parcerias",
            description=(
                "Quer divulgar seu servidor em parceria conosco? Clique no botão abaixo "
                "para iniciar o atendimento."
            ),
            color=discord.Color.blurple(),
        )
        await interaction.channel.send(embed=embed, view=PartnerPanelView())
        await interaction.response.send_message("Painel publicado.", ephemeral=True)


async def on_message(message):
    if message.author.bot or message.guild is None or not isinstance(message.channel, discord.TextChannel):
        return

    state = ticket_data(message.channel.id)
    if (
        state is None
        or state.get("phase") != "awaiting_proof"
        or state.get("user_id") != message.author.id
    ):
        return

    images = [attachment for attachment in message.attachments if is_image_attachment(attachment)]
    if not images:
        if message.attachments:
            await message.channel.send("O comprovante precisa ser enviado como imagem.")
        return

    config = guild_config(message.guild.id)
    staff_role = message.guild.get_role(config["staff_role_id"]) if config else None
    if staff_role is None:
        await message.channel.send(
            "Não consegui localizar o cargo de staff configurado. "
            "Um administrador precisa atualizar `/parcerias configurar`."
        )
        return

    state["phase"] = "awaiting_review"
    save_data()
    await message.channel.send(
        f"{staff_role.mention}, novo comprovante de parceria enviado por {message.author.mention}. "
        "Analise a imagem acima e aprove ou recuse o atendimento.",
        view=PartnerReviewView(),
        allowed_mentions=discord.AllowedMentions(roles=True, users=False),
    )


def setup(bot):
    bot.tree.add_command(PartnershipCommands())
    bot.add_listener(on_message, "on_message")
    bot.add_view(PartnerPanelView())
    bot.add_view(PartnerTextView())
    bot.add_view(PartnerPostedView())
    bot.add_view(PartnerReviewView())
