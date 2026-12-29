"""Sistema de intermediação de transferências de cargos por coins."""

import asyncio
import json
import os
import re

import discord
from discord import app_commands

import roleta


DATA_FILE = "intermedio_coins.json"


def default_guild_data() -> dict:
    return {
        "panel_channel_id": None,
        "category_id": None,
        "embed_title": "Intermediação de cargos",
        "embed_description": (
            "Abra um ticket para negociar a transferência segura de um cargo por coins. "
            "Os dois participantes precisam confirmar os termos antes que um "
            "intermediador possa assumir."
        ),
        "embed_color": 0x5865F2,
        "vouch_channel_id": None,
        "vouch_color": 0x9B59B6,
        "evaluation_channel_id": None,
        "fee_coins": 0,
        "intermediaries": [],
        "tickets": {},
    }


def load_data() -> dict:
    if not os.path.exists(DATA_FILE):
        return {"guilds": {}}
    with open(DATA_FILE, "r", encoding="utf-8") as file:
        data = json.load(file)
    if not isinstance(data, dict) or not isinstance(data.get("guilds"), dict):
        raise ValueError(f"Formato inválido no arquivo {DATA_FILE}.")
    return data


def save_data():
    with open(DATA_FILE, "w", encoding="utf-8") as file:
        json.dump(DATA, file, ensure_ascii=False, indent=2)


DATA = load_data()
_TICKET_LOCKS: dict[int, asyncio.Lock] = {}


def get_guild_data(guild_id: int) -> dict:
    guild_data = DATA["guilds"].setdefault(str(guild_id), default_guild_data())
    defaults = default_guild_data()
    for key, value in defaults.items():
        guild_data.setdefault(key, value)
    return guild_data


def get_ticket(guild_id: int, channel_id: int) -> dict | None:
    return get_guild_data(guild_id)["tickets"].get(str(channel_id))


async def get_configured_text_channel(
    client: discord.Client,
    guild_id: int,
    channel_id: int | None,
    label: str,
) -> discord.TextChannel | None:
    if channel_id is None:
        return None
    channel = client.get_channel(int(channel_id))
    if channel is None:
        try:
            channel = await client.fetch_channel(int(channel_id))
        except (discord.NotFound, discord.Forbidden, discord.HTTPException) as error:
            print(f"Não foi possível localizar o canal de {label} {channel_id}: {error}")
            return None
    if not isinstance(channel, discord.TextChannel) or channel.guild.id != guild_id:
        print(
            f"O canal configurado para {label} {channel_id} "
            "não é um canal de texto deste servidor."
        )
        return None
    return channel


def get_ticket_lock(channel_id: int) -> asyncio.Lock:
    return _TICKET_LOCKS.setdefault(channel_id, asyncio.Lock())


def is_admin(interaction: discord.Interaction) -> bool:
    guild = interaction.guild
    user = interaction.user
    return (
        guild is not None
        and isinstance(user, discord.Member)
        and (
            user.id == guild.owner_id
            or user.guild_permissions.administrator
        )
    )


def is_participant(ticket: dict, user_id: int) -> bool:
    return user_id in ticket.get("participants", [])


def get_seller_and_buyer(
    guild: discord.Guild, ticket: dict
) -> tuple[discord.Member, discord.Member] | None:
    role_id = ticket.get("role_id")
    participants = ticket.get("participants", [])
    if role_id is None or len(participants) != 2:
        return None
    role = guild.get_role(int(role_id))
    members = [guild.get_member(int(member_id)) for member_id in participants]
    if role is None or any(member is None for member in members):
        return None
    participant_roles = ticket.get("participant_roles", {})
    if participant_roles:
        designated_sellers = [
            member for member in members
            if participant_roles.get(str(member.id)) == "seller"
        ]
        designated_buyers = [
            member for member in members
            if participant_roles.get(str(member.id)) == "buyer"
        ]
        if len(designated_sellers) != 1 or len(designated_buyers) != 1:
            return None
        seller = designated_sellers[0]
    else:
        holders = [
            member for member in members
            if any(member_role.id == role.id for member_role in member.roles)
        ]
        if len(holders) != 1:
            return None
        seller = holders[0]
    buyer = members[0] if members[1].id == seller.id else members[1]
    return seller, buyer


async def fetch_seller_and_buyer(
    guild: discord.Guild, ticket: dict
) -> tuple[discord.Member, discord.Member] | None:
    participants = ticket.get("participants", [])
    role_id = ticket.get("role_id")
    if role_id is None or len(participants) != 2:
        return None
    role = guild.get_role(int(role_id))
    if role is None:
        return None
    try:
        members = [
            await guild.fetch_member(int(member_id))
            for member_id in participants
        ]
    except discord.NotFound:
        return None
    participant_roles = ticket.get("participant_roles", {})
    if participant_roles:
        designated_sellers = [
            member for member in members
            if participant_roles.get(str(member.id)) == "seller"
        ]
        designated_buyers = [
            member for member in members
            if participant_roles.get(str(member.id)) == "buyer"
        ]
        if (
            len(designated_sellers) != 1
            or len(designated_buyers) != 1
        ):
            return None
        seller = designated_sellers[0]
    else:
        holders = [
            member for member in members
            if any(member_role.id == role.id for member_role in member.roles)
        ]
        if len(holders) != 1:
            return None
        seller = holders[0]
    buyer = next(member for member in members if member.id != seller.id)
    return seller, buyer


def ticket_stage(ticket: dict) -> int | None:
    if ticket.get("status") == "terms":
        return 6
    if ticket.get("status") != "negotiating":
        return None
    participants = ticket.get("participants", [])
    if len(participants) < 2:
        return 1
    participant_roles = ticket.get("participant_roles", {})
    selected_roles = [
        participant_roles.get(str(member_id)) for member_id in participants
    ]
    if set(selected_roles) != {"seller", "buyer"}:
        if ticket.get("role_id") is not None:
            return 5
        return 2
    if ticket.get("role_id") is None:
        return 3
    if len(set(ticket.get("product_confirmations", []))) < 2:
        return 4
    if ticket.get("amount") is None or ticket.get("fee_payer") not in (
        "buyer",
        "seller",
        "split",
    ):
        return 5
    return 6


def ticket_status_text(ticket: dict) -> str:
    status = ticket.get("status")
    stage = ticket_stage(ticket)
    if status in ("negotiating", "terms") and stage is not None:
        stage_names = {
            1: "Adicionar participante",
            2: "Identificar vendedor e comprador",
            3: "Escolher cargo da loja",
            4: "Confirmar o cargo",
            5: "Informar valor e taxa",
            6: "Confirmar os termos",
        }
        return f"Etapa {stage} de 6 · {stage_names[stage]}"
    return {
        "negotiating": "Aguardando os dados da negociação",
        "terms": "Aguardando confirmação dos dois participantes",
        "ready": "Aguardando um intermediador assumir",
        "claimed": "Intermediação assumida; aguardando confirmação dos pagamentos",
        "paid": "Pagamentos registrados; aguardando a transferência do cargo",
        "complete": "Cargo transferido; intermediação concluída",
        "closed": "Ticket encerrado",
    }.get(status, "Status desconhecido")


def ticket_view(status: str, ticket: dict | None = None) -> discord.ui.View | None:
    return MiddlemanTicketView(status, ticket)


def shop_role_options(guild: discord.Guild) -> list[discord.SelectOption]:
    shop = roleta.get_guild_config(guild.id)["shop"]
    options = []
    for role_id, price in sorted(shop.items(), key=lambda item: int(item[1])):
        role = guild.get_role(int(role_id))
        if role is not None and role.is_assignable():
            options.append(
                discord.SelectOption(
                    label=role.name[:100],
                    description=f"{int(price)} coins na loja",
                    value=str(role.id),
                )
            )
        if len(options) == 25:
            break
    return options


def ticket_embed(guild: discord.Guild, ticket: dict) -> discord.Embed:
    config = get_guild_data(guild.id)
    role_id = ticket.get("role_id")
    role = guild.get_role(int(role_id)) if role_id is not None else None
    status = ticket.get("status")
    stage = ticket_stage(ticket)
    participants = ticket.get("participants", [])
    participant_roles = ticket.get("participant_roles", {})
    product_confirmations = set(ticket.get("product_confirmations", []))
    confirmations = set(ticket.get("confirmations", []))
    fee = int(ticket.get("fee_coins", 0))
    fee_payer = ticket.get("fee_payer")
    fee_names = {"buyer": "Comprador", "seller": "Vendedor", "split": "Dividida"}
    stage_text = {
        1: "Selecione o outro participante.",
        2: "Escolham vendedor e comprador.",
        3: "Vendedor: selecione o cargo da loja.",
        4: "Confirmem o cargo.",
        5: "Informem valor e pagador da taxa.",
        6: "Confirmem os termos.",
    }
    status_text = (
        stage_text.get(stage, ticket_status_text(ticket))
        if status in ("negotiating", "terms")
        else {
            "ready": "Aguardando um intermediador assumir.",
            "claimed": (
                "Participantes: transfiram os coins ao intermediador com "
                "/transferir-coins. O intermediador confirmará o recebimento."
            ),
            "paid": "Intermediador: confira o cargo nos dois membros e transfira.",
            "complete": "Intermediação concluída.",
            "closed": "Ticket encerrado.",
        }.get(status, ticket_status_text(ticket))
    )
    embed = discord.Embed(
        title=config["embed_title"],
        description=f"**{ticket_status_text(ticket)}**\n{status_text}",
        color=(
            0x2ECC71
            if status == "complete"
            else int(config["embed_color"])
        ),
    )

    if stage == 1:
        if participants:
            embed.add_field(
                name="Participante",
                value=f"<@{participants[0]}>",
                inline=False,
            )
    elif participants:
        names = []
        for member_id in participants:
            role_name = participant_roles.get(str(member_id))
            role_label = {
                "seller": "Vendedor",
                "buyer": "Comprador",
            }.get(role_name)
            names.append(
                f"<@{member_id}>" + (f" — {role_label}" if role_label else "")
            )
        embed.add_field(
            name="Participantes",
            value="\n".join(names),
            inline=False,
        )

    if stage == 4:
        embed.add_field(
            name="Cargo",
            value=role.mention if role is not None else "Cargo não encontrado",
            inline=False,
        )
        embed.add_field(
            name="Confirmações",
            value=f"{len(product_confirmations.intersection(participants))}/2",
            inline=True,
        )
    elif stage == 5:
        if role is not None:
            embed.add_field(name="Cargo", value=role.mention, inline=True)
        if ticket.get("amount") is not None:
            embed.add_field(
                name="Valor",
                value=f"{int(ticket['amount'])} coins",
                inline=True,
            )
        embed.add_field(name="Taxa", value=f"{fee} coins", inline=True)
        if fee_payer in fee_names:
            embed.add_field(
                name="Pagador da taxa",
                value=fee_names[fee_payer],
                inline=True,
            )
    elif stage == 6 or status in ("ready", "claimed", "paid", "complete"):
        if role is not None:
            embed.add_field(name="Cargo", value=role.mention, inline=True)
        if ticket.get("amount") is not None:
            embed.add_field(
                name="Valor",
                value=f"{int(ticket['amount'])} coins",
                inline=True,
            )
        embed.add_field(name="Taxa", value=f"{fee} coins", inline=True)
        if fee_payer in fee_names:
            embed.add_field(
                name="Pagador da taxa",
                value=fee_names[fee_payer],
                inline=True,
            )
        if status == "terms":
            embed.add_field(
                name="Confirmações",
                value=f"{len(confirmations.intersection(participants))}/2",
                inline=True,
            )
        if status in ("claimed", "paid", "complete"):
            embed.add_field(
                name="Intermediador",
                value=f"<@{ticket['middleman_id']}>",
                inline=True,
            )
        if status in ("claimed", "paid", "complete"):
            payments = ticket.get("payments", {})
            embed.add_field(
                name="Pagamentos",
                value=(
                    f"Comprador: {'✅' if payments.get('buyer_paid') else '⏳'}\n"
                    f"Vendedor: {'✅' if payments.get('seller_paid') else '⏳'}"
                ),
                inline=True,
            )
        if status == "claimed":
            participants_by_role = {
                ticket.get("participant_roles", {}).get(str(member_id)): member_id
                for member_id in participants
            }
            buyer_id = participants_by_role.get("buyer")
            seller_id = participants_by_role.get("seller")
            buyer_amount = int(ticket.get("amount", 0)) + buyer_fee_due(ticket)
            seller_amount = seller_fee_due(ticket)
            payment_lines = [
                (
                    f"Comprador <@{buyer_id}>: **{buyer_amount} coins**"
                    if buyer_id is not None
                    else f"Comprador: **{buyer_amount} coins**"
                ),
                (
                    f"Vendedor <@{seller_id}>: **{seller_amount} coins**"
                    if seller_id is not None
                    else f"Vendedor: **{seller_amount} coins**"
                ),
            ]
            payment_lines = [
                line.replace("**0 coins**", "**0 coins (sem transferência)**")
                for line in payment_lines
            ]
            embed.add_field(
                name="Como pagar",
                value=(
                    f"Cada participante transfere o valor devido para "
                    f"<@{ticket['middleman_id']}> usando `/transferir-coins`.\n"
                    + "\n".join(payment_lines)
                ),
                inline=False,
            )
    if stage == 5 and fee_payer == "split":
        embed.set_footer(
            text="Na divisão de taxa ímpar, o coin restante cabe ao comprador."
        )
    return embed


def panel_embed(guild_id: int) -> discord.Embed:
    config = get_guild_data(guild_id)
    embed = discord.Embed(
        title=config["embed_title"],
        description=config["embed_description"],
        color=int(config["embed_color"]),
    )
    embed.add_field(
        name="Taxa fixa",
        value=f"{int(config['fee_coins'])} Coins",
        inline=False,
    )
    return embed


async def refresh_ticket(
    guild: discord.Guild, channel: discord.TextChannel, ticket: dict
):
    message_id = ticket.get("message_id")
    if not message_id:
        return
    message = await channel.fetch_message(int(message_id))
    await message.edit(
        embed=ticket_embed(guild, ticket),
        view=ticket_view(ticket.get("status", ""), ticket),
    )


async def fetch_registered_middlemen(
    guild: discord.Guild, guild_data: dict
) -> list[discord.Member]:
    members = []
    for member_id in guild_data["intermediaries"]:
        member = guild.get_member(int(member_id))
        if member is None:
            try:
                member = await guild.fetch_member(int(member_id))
            except discord.NotFound:
                continue
        members.append(member)
    return members


async def update_ticket_access(
    guild: discord.Guild,
    channel: discord.TextChannel,
    ticket: dict,
    *,
    intermediaries_can_view: bool,
):
    guild_data = get_guild_data(guild.id)
    for member_id in ticket["participants"]:
        member = guild.get_member(int(member_id))
        if member is None:
            try:
                member = await guild.fetch_member(int(member_id))
            except discord.NotFound:
                continue
        await channel.set_permissions(
            member,
            view_channel=True,
            send_messages=True,
            read_message_history=True,
        )

    for member in await fetch_registered_middlemen(guild, guild_data):
        await channel.set_permissions(
            member,
            view_channel=intermediaries_can_view,
            send_messages=intermediaries_can_view,
            read_message_history=intermediaries_can_view,
        )


async def set_ticket_ready(
    guild: discord.Guild, channel: discord.TextChannel, ticket: dict
):
    if len(ticket.get("participants", [])) != 2 or ticket.get("role_id") is None:
        return
    if ticket.get("participant_roles") and len(
        set(ticket.get("product_confirmations", []))
    ) < 2:
        ticket["status"] = "terms"
        return
    if await fetch_seller_and_buyer(guild, ticket) is None:
        return
    if ticket.get("amount") is None or ticket.get("fee_payer") not in (
        "buyer",
        "seller",
        "split",
    ):
        return
    if len(set(ticket.get("confirmations", []))) < 2:
        ticket["status"] = "terms"
        return

    ticket["status"] = "ready"
    ticket["payments"] = {
        "buyer_paid": False,
        "seller_paid": seller_fee_due(ticket) == 0,
    }
    ticket["history"].append("Os dois participantes confirmaram os termos.")
    save_data()
    await update_ticket_access(
        guild, channel, ticket, intermediaries_can_view=True
    )


def buyer_fee_due(ticket: dict) -> int:
    fee = int(ticket.get("fee_coins", 0))
    payer = ticket.get("fee_payer")
    if payer == "buyer":
        return fee
    if payer == "split":
        return (fee + 1) // 2
    return 0


def seller_fee_due(ticket: dict) -> int:
    fee = int(ticket.get("fee_coins", 0))
    payer = ticket.get("fee_payer")
    if payer == "seller":
        return fee
    if payer == "split":
        return fee // 2
    return 0


async def open_ticket(interaction: discord.Interaction):
    guild = interaction.guild
    opener = interaction.user
    if guild is None or not isinstance(opener, discord.Member):
        await interaction.response.send_message(
            "O ticket só pode ser aberto dentro de um servidor.", ephemeral=True
        )
        return
    guild_data = get_guild_data(guild.id)
    category_id = guild_data.get("category_id")
    category = guild.get_channel(int(category_id)) if category_id else None
    if category_id and not isinstance(category, discord.CategoryChannel):
        await interaction.response.send_message(
            "A categoria configurada não está disponível. Avise um administrador.",
            ephemeral=True,
        )
        return

    await interaction.response.defer(ephemeral=True, thinking=True)
    bot_member = guild.me
    if bot_member is None and interaction.client.user is not None:
        bot_member = guild.get_member(interaction.client.user.id)
    overwrites = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False)
    }
    if bot_member is not None:
        overwrites[bot_member] = discord.PermissionOverwrite(
            view_channel=True,
            send_messages=True,
            read_message_history=True,
            manage_channels=True,
        )
    overwrites[opener] = discord.PermissionOverwrite(
        view_channel=True,
        send_messages=True,
        read_message_history=True,
    )
    safe_name = re.sub(r"[^a-z0-9-]+", "-", opener.name.lower()).strip("-")[:80]
    channel = await guild.create_text_channel(
        name=f"middleman-{safe_name or 'membro'}",
        category=category,
        overwrites=overwrites,
        reason=f"Ticket de intermediação aberto por {opener}",
    )
    ticket = {
        "creator_id": opener.id,
        "participants": [opener.id],
        "participant_roles": {},
        "role_id": None,
        "amount": None,
        "fee_coins": int(guild_data["fee_coins"]),
        "fee_payer": "split" if int(guild_data["fee_coins"]) == 0 else None,
        "confirmations": [],
        "product_confirmations": [],
        "middleman_id": None,
        "payments": {"buyer_paid": False, "seller_paid": False},
        "status": "negotiating",
        "history": [f"Ticket aberto por {opener.mention}."],
        "message_id": None,
    }
    for member in await fetch_registered_middlemen(guild, guild_data):
        await channel.set_permissions(
            member,
            view_channel=False,
            send_messages=False,
            read_message_history=False,
        )

    message = await channel.send(
        content=opener.mention,
        embed=ticket_embed(guild, ticket),
        view=MiddlemanTicketView("negotiating", ticket),
    )
    ticket["message_id"] = message.id
    guild_data["tickets"][str(channel.id)] = ticket
    save_data()
    await interaction.edit_original_response(
        content=(
            f"Ticket criado: {channel.mention}\n"
            "Qual membro será adicionado à negociação?"
        ),
        view=SetupSelectView(
            AddParticipantSelect(guild.id, channel.id, opener.id)
        ),
    )


class MiddlemanActionButton(discord.ui.Button):
    def __init__(self, action: str, label: str, style: discord.ButtonStyle, emoji: str):
        super().__init__(
            label=label,
            style=style,
            emoji=emoji,
            custom_id=f"middleman:ticket:{action}",
        )
        self.action = action

    async def callback(self, interaction: discord.Interaction):
        view = self.view
        if isinstance(view, (MiddlemanTicketView, MiddlemanPanelView)):
            await view.handle_action(interaction, self.action)


async def advance_to_terms(
    guild: discord.Guild,
    channel: discord.TextChannel,
    ticket: dict,
):
    legacy_role_flow = (
        ticket.get("role_id") is not None
        and not ticket.get("participant_roles")
    )
    if (
        len(ticket.get("participants", [])) != 2
        or ticket.get("role_id") is None
        or ticket.get("amount") is None
        or ticket.get("fee_payer") not in ("buyer", "seller", "split")
        or ticket.get("status") != "negotiating"
    ):
        return
    if not legacy_role_flow and (
        len(ticket.get("participant_roles", {})) != 2
        or len(set(ticket.get("product_confirmations", []))) != 2
    ):
        return
    if await fetch_seller_and_buyer(guild, ticket) is None:
        return
    ticket["status"] = "terms"
    ticket["confirmations"] = []
    ticket["history"].append("Dados completos; aguardando confirmação dos participantes.")
    save_data()
    await refresh_ticket(guild, channel, ticket)


class AddParticipantSelect(discord.ui.UserSelect):
    def __init__(self, guild_id: int, channel_id: int, creator_id: int):
        super().__init__(
            placeholder="Selecione a outra pessoa da negociação",
            min_values=1,
            max_values=1,
            custom_id="middleman:setup:participant",
        )
        self.guild_id = guild_id
        self.channel_id = channel_id
        self.creator_id = creator_id

    async def callback(self, interaction: discord.Interaction):
        if (
            interaction.guild is None
            or interaction.guild.id != self.guild_id
            or interaction.channel_id != self.channel_id
            or interaction.user.id != self.creator_id
        ):
            await interaction.response.send_message(
                "Somente quem abriu o ticket pode escolher o outro participante.",
                ephemeral=True,
            )
            return
        selected = self.values[0]
        if not isinstance(selected, discord.Member) or selected.bot:
            await interaction.response.send_message(
                "Selecione outro membro humano deste servidor.", ephemeral=True
            )
            return

        channel = interaction.channel
        await interaction.response.defer(ephemeral=True, thinking=True)
        async with get_ticket_lock(self.channel_id):
            ticket = get_ticket(self.guild_id, self.channel_id)
            if (
                not isinstance(channel, discord.TextChannel)
                or ticket is None
                or ticket.get("status") != "negotiating"
                or len(ticket.get("participants", [])) != 1
            ):
                await interaction.edit_original_response(
                    content="Este ticket não está mais aceitando outro participante."
                )
                return
            if selected.id == self.creator_id:
                await interaction.edit_original_response(
                    content="Escolha outra pessoa para participar da negociação."
                )
                return

            await channel.set_permissions(
                selected,
                view_channel=True,
                send_messages=True,
                read_message_history=True,
            )
            ticket["participants"].append(selected.id)
            ticket.setdefault("participant_roles", {})
            ticket["history"].append(f"{selected.mention} foi adicionado ao ticket.")
            save_data()
            await refresh_ticket(interaction.guild, channel, ticket)
        await interaction.edit_original_response(
            content=(
                f"{selected.mention} foi adicionado. Etapa 2: cada participante "
                "deve escolher no ticket se será vendedor ou comprador."
            ),
            view=None,
        )


class ShopRoleSelect(discord.ui.Select):
    def __init__(self, guild: discord.Guild, channel_id: int):
        self.guild_id = guild.id
        self.channel_id = channel_id
        super().__init__(
            placeholder="Selecione um cargo da loja",
            min_values=1,
            max_values=1,
            options=shop_role_options(guild),
            custom_id=f"middleman:setup:role:{channel_id}",
        )

    async def callback(self, interaction: discord.Interaction):
        guild = interaction.guild
        channel = interaction.channel
        if (
            guild is None
            or guild.id != self.guild_id
            or not isinstance(channel, discord.TextChannel)
            or channel.id != self.channel_id
        ):
            await interaction.response.send_message(
                "Este formulário pertence a outro ticket.", ephemeral=True
            )
            return
        ticket = get_ticket(guild.id, channel.id)
        if (
            ticket is None
            or ticket.get("status") != "negotiating"
            or ticket_stage(ticket) != 3
            or ticket.get("participant_roles", {}).get(str(interaction.user.id))
            != "seller"
        ):
            await interaction.response.send_message(
                "Somente o vendedor pode escolher o cargo na etapa 3.",
                ephemeral=True,
            )
            return

        shop = roleta.get_guild_config(guild.id)["shop"]
        role_id = int(self.values[0])
        role = guild.get_role(role_id)
        if str(role_id) not in shop or role is None or not role.is_assignable():
            await interaction.response.send_message(
                "Esse cargo não está mais disponível para transferência.",
                ephemeral=True,
            )
            return

        ticket["role_id"] = role.id
        ticket["product_confirmations"] = []
        ticket["history"].append(f"Cargo selecionado: {role.mention}.")
        await interaction.response.defer(ephemeral=True, thinking=True)
        save_data()
        await refresh_ticket(guild, channel, ticket)
        await interaction.edit_original_response(
            content=f"Cargo selecionado: {role.mention}."
        )


class FeePayerSelect(discord.ui.Select):
    def __init__(self, guild_id: int, channel_id: int):
        super().__init__(
            placeholder="Quem pagará a taxa do intermediador?",
            min_values=1,
            max_values=1,
            options=[
                discord.SelectOption(label="Comprador", value="buyer"),
                discord.SelectOption(label="Vendedor", value="seller"),
                discord.SelectOption(label="Dividida entre os dois", value="split"),
            ],
            custom_id="middleman:setup:fee",
        )
        self.guild_id = guild_id
        self.channel_id = channel_id

    async def callback(self, interaction: discord.Interaction):
        guild = interaction.guild
        channel = interaction.channel
        if (
            guild is None
            or guild.id != self.guild_id
            or not isinstance(channel, discord.TextChannel)
            or channel.id != self.channel_id
        ):
            await interaction.response.send_message(
                "Esta seleção pertence a outro ticket.", ephemeral=True
            )
            return
        ticket = get_ticket(guild.id, channel.id)
        if (
            ticket is None
            or ticket.get("status") != "negotiating"
            or not is_participant(ticket, interaction.user.id)
            or len(ticket.get("participants", [])) != 2
            or ticket_stage(ticket) != 5
        ):
            await interaction.response.send_message(
                "A taxa só pode ser definida na etapa 5 da negociação.",
                ephemeral=True,
            )
            return
        ticket["fee_payer"] = self.values[0]
        fee_names = {"buyer": "comprador", "seller": "vendedor", "split": "ambos"}
        ticket["history"].append(
            f"A taxa será paga por {fee_names[ticket['fee_payer']]}."
        )
        await interaction.response.defer(ephemeral=True, thinking=True)
        await advance_to_terms(guild, channel, ticket)
        save_data()
        if ticket["status"] != "terms":
            await refresh_ticket(guild, channel, ticket)
        await interaction.edit_original_response(
            content=(
                f"Pagador da taxa definido: {fee_names[ticket['fee_payer']]}. "
                + (
                    "Os termos estão prontos para confirmação."
                    if ticket["status"] == "terms"
                    else "Informe o valor negociado em coins no ticket."
                )
            ),
            view=None,
        )


class DealAmountModal(discord.ui.Modal, title="Valor da negociação"):
    amount_input = discord.ui.TextInput(
        label="Valor negociado em coins",
        placeholder="Exemplo: 1000",
        min_length=1,
        max_length=10,
    )

    def __init__(self, guild_id: int, channel_id: int):
        super().__init__(timeout=300)
        self.guild_id = guild_id
        self.channel_id = channel_id

    async def on_submit(self, interaction: discord.Interaction):
        guild = interaction.guild
        channel = interaction.channel
        if (
            guild is None
            or guild.id != self.guild_id
            or not isinstance(channel, discord.TextChannel)
            or channel.id != self.channel_id
        ):
            await interaction.response.send_message(
                "Este formulário pertence a outro ticket.", ephemeral=True
            )
            return
        ticket = get_ticket(guild.id, channel.id)
        if (
            ticket is None
            or ticket.get("status") != "negotiating"
            or not is_participant(ticket, interaction.user.id)
            or len(ticket.get("participants", [])) != 2
            or ticket_stage(ticket) != 5
        ):
            await interaction.response.send_message(
                "Somente os participantes podem inserir o valor neste ticket.",
                ephemeral=True,
            )
            return
        raw_amount = str(self.amount_input.value).strip()
        if not raw_amount.isdecimal():
            await interaction.response.send_message(
                "Informe apenas números inteiros para o valor em coins.",
                ephemeral=True,
            )
            return
        amount = int(raw_amount)
        if not 1 <= amount <= 2147483647:
            await interaction.response.send_message(
                "O valor deve ser de 1 a 2.147.483.647 coins.", ephemeral=True
            )
            return
        ticket["amount"] = amount
        ticket["history"].append(f"Valor negociado informado: {amount} coins.")
        await interaction.response.defer(ephemeral=True, thinking=True)
        await advance_to_terms(guild, channel, ticket)
        save_data()
        if ticket["status"] != "terms":
            await refresh_ticket(guild, channel, ticket)
        await interaction.edit_original_response(
            content=(
                f"Valor registrado: **{amount} coins**. "
                + (
                    "Os dois participantes já podem confirmar os termos."
                    if ticket["status"] == "terms"
                    else "Defina quem paga a taxa, se ainda não foi escolhido."
                )
            ),
            view=None,
        )


class SetupSelectView(discord.ui.View):
    def __init__(self, item: discord.ui.Item):
        super().__init__(timeout=180)
        self.add_item(item)


class MiddlemanTicketView(discord.ui.View):
    def __init__(self, status: str | None = None, ticket: dict | None = None):
        super().__init__(timeout=None)
        actions = [
            ("add_participant", "Adicionar participante", discord.ButtonStyle.secondary, "👥"),
            ("cancel", "Cancelar negociação", discord.ButtonStyle.danger, "✖️"),
            ("identify_seller", "Sou o vendedor", discord.ButtonStyle.primary, "🛍️"),
            ("identify_buyer", "Sou o comprador", discord.ButtonStyle.secondary, "🪙"),
            ("select_role", "Escolher cargo da loja", discord.ButtonStyle.secondary, "🎭"),
            ("confirm_product", "Confirmar cargo", discord.ButtonStyle.primary, "✅"),
            ("select_fee", "Escolher pagador da taxa", discord.ButtonStyle.secondary, "🪙"),
            ("set_amount", "Informar valor", discord.ButtonStyle.secondary, "💰"),
            ("confirm_terms", "Confirmar termos", discord.ButtonStyle.primary, "✅"),
            ("confirm_received", "Confirmar recebimento dos coins", discord.ButtonStyle.success, "✅"),
            ("claim", "Assumir ticket", discord.ButtonStyle.primary, "🤝"),
            ("release", "Transferir cargo", discord.ButtonStyle.success, "🎁"),
            ("close", "Fechar ticket", discord.ButtonStyle.danger, "🔒"),
        ]
        stage = ticket_stage(ticket or {}) if ticket is not None else None
        active_actions = {
            1: {"add_participant", "cancel"},
            2: {"identify_seller", "identify_buyer"},
            3: {"select_role"},
            4: {"confirm_product"},
            5: {
                action
                for action, missing in (
                    ("select_fee", (ticket or {}).get("fee_payer") not in ("buyer", "seller", "split")),
                    ("set_amount", (ticket or {}).get("amount") is None),
                )
                if missing
            },
            6: {"confirm_terms"},
        }.get(stage, set())
        if status == "terms":
            active_actions = {"confirm_terms"}
        elif status == "ready":
            active_actions = {"claim"}
        elif status == "claimed":
            active_actions = {"confirm_received"}
        elif status == "paid":
            active_actions = {"release"}
        elif status == "complete":
            active_actions = {"close"}
        for action, label, style, emoji in actions:
            if (
                status is None
                or action in active_actions
            ):
                self.add_item(MiddlemanActionButton(action, label, style, emoji))

    async def handle_action(self, interaction: discord.Interaction, action: str):
        guild = interaction.guild
        channel = interaction.channel
        if guild is None or not isinstance(channel, discord.TextChannel):
            await interaction.response.send_message(
                "Esta ação só pode ser usada no canal do ticket.", ephemeral=True
            )
            return
        lock = get_ticket_lock(channel.id)
        async with lock:
            ticket = get_ticket(guild.id, channel.id)
            if ticket is None:
                await interaction.response.send_message(
                    "Os dados deste ticket não foram encontrados.", ephemeral=True
                )
                return
            user_id = interaction.user.id
            if action == "add_participant":
                await self.add_participant(interaction, guild, channel, ticket)
            elif action == "cancel":
                await self.cancel_ticket(interaction, channel, ticket, user_id)
            elif action in ("identify_seller", "identify_buyer"):
                await self.identify_role(
                    interaction,
                    guild,
                    channel,
                    ticket,
                    user_id,
                    action.removeprefix("identify_"),
                )
            elif action == "select_role":
                await self.select_role(interaction, guild, channel, ticket)
            elif action == "confirm_product":
                await self.confirm_product(
                    interaction, guild, channel, ticket, user_id
                )
            elif action == "select_fee":
                await self.select_fee(interaction, guild, channel, ticket)
            elif action == "set_amount":
                await self.set_amount(interaction, channel, ticket)
            elif action == "confirm_terms":
                await self.confirm_terms(interaction, channel, ticket, user_id)
            elif action == "claim":
                await self.claim(interaction, guild, channel, ticket, user_id)
            elif action == "confirm_received":
                await self.confirm_payment_received(
                    interaction, guild, channel, ticket, user_id
                )
            elif action == "release":
                await self.release_role(
                    interaction, guild, channel, ticket, user_id
                )
            elif action == "close":
                await self.close_ticket(interaction, channel, ticket, user_id)

    async def cancel_ticket(
        self,
        interaction: discord.Interaction,
        channel: discord.TextChannel,
        ticket: dict,
        user_id: int,
    ):
        if (
            ticket.get("status") != "negotiating"
            or ticket_stage(ticket) != 1
            or ticket.get("creator_id") != user_id
        ):
            await interaction.response.send_message(
                "Somente quem abriu o ticket pode cancelar antes de adicionar "
                "o outro participante.",
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        ticket["status"] = "closed"
        ticket["history"].append(f"<@{user_id}> cancelou a negociação.")
        save_data()
        await interaction.edit_original_response(
            content="Negociação cancelada. O canal do ticket será removido."
        )
        await channel.delete(reason=f"Ticket de intermediação cancelado por {user_id}")

    async def identify_role(
        self,
        interaction: discord.Interaction,
        guild: discord.Guild,
        channel: discord.TextChannel,
        ticket: dict,
        user_id: int,
        participant_role: str,
    ):
        if (
            ticket.get("status") != "negotiating"
            or ticket_stage(ticket) != 2
            or not is_participant(ticket, user_id)
        ):
            await interaction.response.send_message(
                "A identificação de vendedor/comprador só está disponível "
                "na etapa 2.",
                ephemeral=True,
            )
            return
        roles = ticket.setdefault("participant_roles", {})
        if any(
            assigned_role == participant_role and int(member_id) != user_id
            for member_id, assigned_role in roles.items()
        ):
            await interaction.response.send_message(
                "O outro participante já escolheu esse papel. Escolha o papel "
                "oposto.",
                ephemeral=True,
            )
            return
        previous_role = roles.get(str(user_id))
        roles[str(user_id)] = participant_role
        if previous_role != participant_role:
            names = {"seller": "vendedor", "buyer": "comprador"}
            ticket["history"].append(
                f"<@{user_id}> se identificou como {names[participant_role]}."
            )
        await interaction.response.defer(ephemeral=True, thinking=True)
        save_data()
        await refresh_ticket(guild, channel, ticket)
        await interaction.edit_original_response(
            content=(
                "Papéis definidos. Etapa 3: o vendedor deve escolher o cargo "
                "da loja da roleta no ticket."
                if len(roles) == 2 and set(roles.values()) == {"seller", "buyer"}
                else "Sua escolha foi registrada. Aguardando o outro participante."
            ),
        )

    async def confirm_product(
        self,
        interaction: discord.Interaction,
        guild: discord.Guild,
        channel: discord.TextChannel,
        ticket: dict,
        user_id: int,
    ):
        if (
            ticket.get("status") != "negotiating"
            or ticket_stage(ticket) != 4
            or not is_participant(ticket, user_id)
        ):
            await interaction.response.send_message(
                "A confirmação do cargo só está disponível na etapa 4.",
                ephemeral=True,
            )
            return
        role_id = ticket.get("role_id")
        if role_id is None or guild.get_role(int(role_id)) is None:
            await interaction.response.send_message(
                "O cargo negociado não está mais disponível.", ephemeral=True
            )
            return
        confirmations = ticket.setdefault("product_confirmations", [])
        if user_id in confirmations:
            await interaction.response.send_message(
                "Você já confirmou o cargo.", ephemeral=True
            )
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        if await fetch_seller_and_buyer(guild, ticket) is None:
            await interaction.edit_original_response(
                content=(
                    "Não consegui validar os participantes. "
                    "Confira os dados e tente novamente."
                )
            )
            return
        confirmations.append(user_id)
        ticket["history"].append(f"<@{user_id}> confirmou o cargo negociado.")
        save_data()
        await refresh_ticket(guild, channel, ticket)
        await interaction.edit_original_response(
            content=(
                "Cargo confirmado pelos dois. Etapa 5: informe o valor em coins "
                "e defina quem pagará a taxa."
                if len(set(confirmations)) == 2
                else "Confirmação registrada. Aguardando o outro participante."
            )
        )

    async def add_participant(
        self,
        interaction: discord.Interaction,
        guild: discord.Guild,
        channel: discord.TextChannel,
        ticket: dict,
    ):
        if (
            ticket.get("status") != "negotiating"
            or ticket.get("creator_id") != interaction.user.id
        ):
            await interaction.response.send_message(
                "Somente quem abriu o ticket pode escolher o outro participante.",
                ephemeral=True,
            )
            return
        if len(ticket["participants"]) != 1:
            await interaction.response.send_message(
                "O outro participante já foi selecionado.", ephemeral=True
            )
            return
        await interaction.response.send_message(
            "Selecione o outro participante:",
            view=SetupSelectView(
                AddParticipantSelect(guild.id, channel.id, interaction.user.id)
            ),
            ephemeral=True,
        )

    async def select_role(
        self,
        interaction: discord.Interaction,
        guild: discord.Guild,
        channel: discord.TextChannel,
        ticket: dict,
    ):
        if (
            ticket.get("status") != "negotiating"
            or not is_participant(ticket, interaction.user.id)
            or ticket_stage(ticket) != 3
        ):
            await interaction.response.send_message(
                "A escolha do cargo está disponível na etapa 3.",
                ephemeral=True,
            )
            return
        if ticket.get("participant_roles", {}).get(str(interaction.user.id)) != "seller":
            await interaction.response.send_message(
                "Somente o vendedor pode escolher o cargo negociado.",
                ephemeral=True,
            )
            return
        role_options = shop_role_options(guild)
        if not role_options:
            await interaction.response.send_message(
                "A loja não possui cargos disponíveis.", ephemeral=True
            )
            return
        await interaction.response.send_message(
            "Selecione o cargo negociado:",
            view=SetupSelectView(ShopRoleSelect(guild, channel.id)),
            ephemeral=True,
        )

    async def select_fee(
        self,
        interaction: discord.Interaction,
        guild: discord.Guild,
        channel: discord.TextChannel,
        ticket: dict,
    ):
        if (
            ticket.get("status") != "negotiating"
            or not is_participant(ticket, interaction.user.id)
            or len(ticket["participants"]) != 2
            or ticket_stage(ticket) != 5
        ):
            await interaction.response.send_message(
                "O pagador da taxa só pode ser escolhido na etapa 5.",
                ephemeral=True,
            )
            return
        await interaction.response.send_message(
            "Quem deve pagar a taxa do intermediador?",
            view=SetupSelectView(FeePayerSelect(guild.id, channel.id)),
            ephemeral=True,
        )

    async def set_amount(
        self,
        interaction: discord.Interaction,
        channel: discord.TextChannel,
        ticket: dict,
    ):
        if (
            ticket.get("status") != "negotiating"
            or not is_participant(ticket, interaction.user.id)
            or len(ticket["participants"]) != 2
            or ticket_stage(ticket) != 5
        ):
            await interaction.response.send_message(
                "O valor só pode ser informado na etapa 5.",
                ephemeral=True,
            )
            return
        await interaction.response.send_modal(
            DealAmountModal(interaction.guild.id, channel.id)
        )

    async def close_ticket(
        self,
        interaction: discord.Interaction,
        channel: discord.TextChannel,
        ticket: dict,
        user_id: int,
    ):
        if ticket.get("status") != "complete" or ticket.get("middleman_id") != user_id:
            await interaction.response.send_message(
                "Somente o intermediador responsável pode fechar a intermediação "
                "depois que ela for concluída.",
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        ticket["status"] = "closed"
        ticket["history"].append(f"<@{user_id}> fechou o ticket.")
        save_data()
        await interaction.edit_original_response(
            content="Intermediação encerrada. Fechando o canal do ticket."
        )
        await channel.delete(reason=f"Ticket de intermediação encerrado por {user_id}")

    async def confirm_terms(
        self,
        interaction: discord.Interaction,
        channel: discord.TextChannel,
        ticket: dict,
        user_id: int,
    ):
        if ticket.get("status") != "terms" or not is_participant(ticket, user_id):
            await interaction.response.send_message(
                "Os termos ainda não estão prontos para confirmação.", ephemeral=True
            )
            return
        if not get_guild_data(interaction.guild.id)["intermediaries"]:
            await interaction.response.send_message(
                "Ainda não há intermediadores cadastrados. Um administrador "
                "precisa cadastrar alguém antes da confirmação dos termos.",
                ephemeral=True,
            )
            return
        if user_id in ticket["confirmations"]:
            await interaction.response.send_message(
                "Você já confirmou os termos desta negociação.", ephemeral=True
            )
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        if await fetch_seller_and_buyer(interaction.guild, ticket) is None:
            await interaction.edit_original_response(
                content=(
                    "Não consegui validar os participantes ou o cargo. "
                    "Confira os dados e tente novamente."
                )
            )
            return
        ticket["confirmations"].append(user_id)
        ticket["history"].append(f"<@{user_id}> confirmou os termos.")
        await set_ticket_ready(interaction.guild, channel, ticket)
        save_data()
        await refresh_ticket(interaction.guild, channel, ticket)
        await interaction.edit_original_response(
            content=(
                "Termos confirmados. O ticket agora está disponível aos "
                "intermediadores."
                if ticket["status"] == "ready"
                else "Confirmação registrada. Aguardando o outro participante."
            )
        )

    async def claim(
        self,
        interaction: discord.Interaction,
        guild: discord.Guild,
        channel: discord.TextChannel,
        ticket: dict,
        user_id: int,
    ):
        guild_data = get_guild_data(guild.id)
        if ticket.get("status") != "ready":
            await interaction.response.send_message(
                "Este ticket ainda não está disponível para ser assumido.",
                ephemeral=True,
            )
            return
        if user_id not in guild_data["intermediaries"]:
            await interaction.response.send_message(
                "Somente um intermediador cadastrado pode assumir este ticket.",
                ephemeral=True,
            )
            return
        if is_participant(ticket, user_id):
            await interaction.response.send_message(
                "Os participantes da negociação não podem assumir o próprio ticket.",
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        ticket["middleman_id"] = user_id
        ticket["status"] = "claimed"
        ticket["history"].append(f"<@{user_id}> assumiu o ticket.")
        await update_ticket_access(
            guild, channel, ticket, intermediaries_can_view=True
        )
        save_data()
        await refresh_ticket(guild, channel, ticket)
        await interaction.edit_original_response(content="Você assumiu este ticket.")

    async def confirm_payment_received(
        self,
        interaction: discord.Interaction,
        guild: discord.Guild,
        channel: discord.TextChannel,
        ticket: dict,
        user_id: int,
    ):
        if ticket.get("status") != "claimed":
            await interaction.response.send_message(
                "Este ticket não está aguardando confirmação de recebimento.",
                ephemeral=True,
            )
            return
        if ticket.get("middleman_id") != user_id:
            await interaction.response.send_message(
                "Somente o intermediador responsável pode confirmar o recebimento "
                "dos coins.",
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        ticket["payments"]["buyer_paid"] = True
        ticket["payments"]["seller_paid"] = True
        ticket["status"] = "paid"
        ticket["history"].append(
            f"<@{user_id}> confirmou o recebimento dos coins dos participantes."
        )
        save_data()
        await refresh_ticket(guild, channel, ticket)
        await interaction.edit_original_response(
            content=(
                "Recebimento dos coins confirmado. Agora você pode transferir "
                "o cargo ao comprador."
            )
        )

    async def release_role(
        self,
        interaction: discord.Interaction,
        guild: discord.Guild,
        channel: discord.TextChannel,
        ticket: dict,
        user_id: int,
    ):
        if ticket.get("status") != "paid" or ticket.get("middleman_id") != user_id:
            await interaction.response.send_message(
                "Somente o intermediador responsável pode liberar o cargo "
                "após os pagamentos.", ephemeral=True
            )
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        parties = await fetch_seller_and_buyer(guild, ticket)
        if parties is None:
            await interaction.edit_original_response(
                content=(
                    "Não consegui identificar vendedor, comprador e cargo. "
                    "A transferência não foi realizada."
                )
            )
            return
        seller, buyer = parties
        role = guild.get_role(int(ticket["role_id"]))
        if (
            role is None
            or not role.is_assignable()
            or all(member_role.id != role.id for member_role in seller.roles)
        ):
            await interaction.edit_original_response(
                content=(
                    "O cargo não está mais transferível pelo bot. Nenhuma "
                    "alteração foi feita; verifique a hierarquia e as permissões."
                )
            )
            return

        try:
            await buyer.add_roles(role, reason="Cargo entregue em intermediação")
        except (discord.Forbidden, discord.HTTPException):
            await interaction.edit_original_response(
                content="Não consegui atribuir o cargo ao comprador. "
                "Os coins permanecem com o intermediador."
            )
            return
        try:
            await seller.remove_roles(role, reason="Cargo transferido em intermediação")
        except (discord.Forbidden, discord.HTTPException):
            try:
                await buyer.remove_roles(
                    role, reason="Reversão de transferência incompleta"
                )
            except (discord.Forbidden, discord.HTTPException):
                ticket["history"].append(
                    "Falha parcial: o comprador recebeu o cargo, mas a reversão "
                    "automática também falhou. Requer intervenção administrativa."
                )
                save_data()
                await refresh_ticket(guild, channel, ticket)
                await interaction.edit_original_response(
                    content="Falha parcial ao mover o cargo. O comprador recebeu "
                    "o cargo, mas o bot não conseguiu removê-lo nem reverter a "
                    "atribuição. Um administrador precisa resolver manualmente."
                )
                return
            await interaction.edit_original_response(
                content="Não consegui remover o cargo do vendedor. A atribuição "
                "temporária ao comprador foi revertida; os coins continuam com "
                "o intermediador."
            )
            return

        ticket["channel_id"] = channel.id
        ticket["seller_id"] = seller.id
        ticket["buyer_id"] = buyer.id
        ticket["completed_role_name"] = role.name
        ticket["completed_at"] = discord.utils.utcnow().isoformat()
        ticket.setdefault("evaluations", {})
        ticket["status"] = "complete"
        ticket["history"].append(
            f"<@{user_id}> transferiu {role.mention} de {seller.mention} "
            f"para {buyer.mention}."
        )
        save_data()
        await refresh_ticket(guild, channel, ticket)
        await interaction.edit_original_response(
            content=f"{role.mention} foi transferido para {buyer.mention}. "
            "O repasse dos coins ao vendedor fica a cargo do intermediador."
        )
        await send_completion_notifications(interaction.client, guild, ticket)


class MiddlemanPanelView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(
            MiddlemanActionButton(
                "open", "Abrir ticket de intermediação",
                discord.ButtonStyle.primary, "🤝",
            )
        )

    async def handle_action(self, interaction: discord.Interaction, action: str):
        if action == "open":
            await open_ticket(interaction)


def vouch_embed(ticket: dict, color: int) -> discord.Embed:
    embed = discord.Embed(
        title="Intermediação concluída",
        description="Uma negociação intermediada foi concluída. Informações abaixo:",
        color=color,
    )
    embed.add_field(
        name="Valor",
        value=f"{int(ticket['amount']):,} coins".replace(",", "."),
        inline=False,
    )
    embed.add_field(
        name="Participantes",
        value=(
            f"<@{ticket['seller_id']}> e <@{ticket['buyer_id']}>"
        ),
        inline=False,
    )
    embed.add_field(
        name="Cargo negociado",
        value=ticket.get("completed_role_name", "Cargo não identificado"),
        inline=False,
    )
    return embed


async def send_completion_vouch(
    client: discord.Client, guild: discord.Guild, ticket: dict
):
    guild_data = get_guild_data(guild.id)
    channel_id = guild_data.get("vouch_channel_id")
    if channel_id is None:
        print(
            f"Vouch do ticket {ticket.get('channel_id')} não publicado: "
            "o canal de vouches não está configurado."
        )
        return
    channel = await get_configured_text_channel(
        client, guild.id, channel_id, "vouches"
    )
    if channel is None:
        return
    try:
        message = await channel.send(
            embed=vouch_embed(ticket, int(guild_data["vouch_color"]))
        )
    except (discord.Forbidden, discord.HTTPException) as error:
        print(f"Não foi possível publicar o vouch no canal {channel.id}: {error}")
        return
    ticket["vouch_message_id"] = message.id
    save_data()


class MiddlemanEvaluationCommentModal(discord.ui.Modal, title="Avaliar intermediador"):
    comment = discord.ui.TextInput(
        label="Comentário (opcional)",
        placeholder="Conte como foi a intermediação...",
        style=discord.TextStyle.paragraph,
        required=False,
        max_length=1000,
    )

    def __init__(
        self,
        guild_id: int,
        ticket_id: int,
        participant_id: int,
        middleman_id: int,
        rating: int,
    ):
        super().__init__(timeout=300)
        self.guild_id = guild_id
        self.ticket_id = ticket_id
        self.participant_id = participant_id
        self.middleman_id = middleman_id
        self.rating = rating

    async def on_submit(self, interaction: discord.Interaction):
        if interaction.user.id != self.participant_id:
            await interaction.response.send_message(
                "Este formulário de avaliação foi enviado para outra pessoa.",
                ephemeral=True,
            )
            return
        guild_data = DATA["guilds"].get(str(self.guild_id))
        ticket = (
            guild_data.get("tickets", {}).get(str(self.ticket_id))
            if guild_data
            else None
        )
        if ticket is None or self.participant_id not in ticket.get("participants", []):
            await interaction.response.send_message(
                "Não encontrei os dados desta negociação.", ephemeral=True
            )
            return
        if str(self.participant_id) in ticket.setdefault("evaluations", {}):
            await interaction.response.send_message(
                "Você já enviou uma avaliação para esta intermediação.",
                ephemeral=True,
            )
            return

        channel = await get_configured_text_channel(
            interaction.client,
            self.guild_id,
            guild_data.get("evaluation_channel_id"),
            "avaliações",
        )
        if channel is None:
            await interaction.response.send_message(
                "O canal de avaliações não está configurado ou não está disponível. "
                "Avise um administrador.",
                ephemeral=True,
            )
            return

        async with get_ticket_lock(self.ticket_id):
            if str(self.participant_id) in ticket.setdefault("evaluations", {}):
                await interaction.response.send_message(
                    "Você já enviou uma avaliação para esta intermediação.",
                    ephemeral=True,
                )
                return
            await interaction.response.defer(ephemeral=True, thinking=True)
            stars = "⭐" * self.rating
            embed = discord.Embed(
                title="⭐ Avaliação de intermediação recebida",
                description="Uma avaliação sobre o atendimento do intermediador foi recebida.",
                color=int(guild_data.get("vouch_color", 0x9B59B6)),
            )
            embed.add_field(
                name="Nota", value=f"{stars}  {self.rating}/5", inline=False
            )
            embed.add_field(
                name="Usuário", value=f"<@{self.participant_id}>", inline=True
            )
            embed.add_field(
                name="Intermediador", value=f"<@{self.middleman_id}>", inline=True
            )
            embed.add_field(
                name="Cargo negociado",
                value=ticket.get("completed_role_name", "Não identificado"),
                inline=True,
            )
            embed.add_field(
                name="Valor",
                value=f"{int(ticket.get('amount', 0)):,} coins".replace(",", "."),
                inline=True,
            )
            embed.add_field(
                name="Comentário",
                value=str(self.comment.value).strip() or "Sem comentário.",
                inline=False,
            )
            embed.set_footer(text=f"Ticket de intermediação • {self.ticket_id}")
            try:
                await channel.send(embed=embed)
            except (discord.Forbidden, discord.HTTPException) as error:
                print(
                    f"Não foi possível publicar a avaliação do ticket "
                    f"{self.ticket_id} no canal {channel.id}: {error}"
                )
                await interaction.edit_original_response(
                    content="Não foi possível publicar sua avaliação. "
                    "Tente novamente mais tarde."
                )
                return
            ticket["evaluations"][str(self.participant_id)] = {
                "rating": self.rating,
                "comment": str(self.comment.value).strip(),
            }
            save_data()
            await interaction.edit_original_response(
                content="Obrigado! Sua avaliação foi enviada."
            )


class MiddlemanEvaluationRatingButton(discord.ui.Button):
    def __init__(
        self,
        guild_id: int,
        ticket_id: int,
        participant_id: int,
        middleman_id: int,
        rating: int,
    ):
        super().__init__(
            label=f"{rating}/5",
            style=discord.ButtonStyle.primary,
            emoji="⭐",
        )
        self.guild_id = guild_id
        self.ticket_id = ticket_id
        self.participant_id = participant_id
        self.middleman_id = middleman_id
        self.rating = rating

    async def callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.participant_id:
            await interaction.response.send_message(
                "Este formulário de avaliação foi enviado para outra pessoa.",
                ephemeral=True,
            )
            return
        await interaction.response.send_modal(
            MiddlemanEvaluationCommentModal(
                self.guild_id,
                self.ticket_id,
                self.participant_id,
                self.middleman_id,
                self.rating,
            )
        )


class MiddlemanEvaluationView(discord.ui.View):
    def __init__(
        self,
        guild_id: int,
        ticket_id: int,
        participant_id: int,
        middleman_id: int,
    ):
        super().__init__(timeout=86400)
        for rating in range(1, 6):
            self.add_item(
                MiddlemanEvaluationRatingButton(
                    guild_id, ticket_id, participant_id, middleman_id, rating
                )
            )


async def send_middleman_evaluation_requests(
    client: discord.Client,
    guild: discord.Guild,
    ticket: dict,
):
    guild_data = get_guild_data(guild.id)
    if guild_data.get("evaluation_channel_id") is None:
        print(
            f"Pedidos de avaliação do ticket {ticket.get('channel_id')} "
            "não enviados: o canal de avaliações não está configurado."
        )
        return
    evaluation_channel = await get_configured_text_channel(
        client,
        guild.id,
        guild_data["evaluation_channel_id"],
        "avaliações",
    )
    if evaluation_channel is None:
        return
    sent_to = set(ticket.setdefault("evaluation_requests_sent", []))
    for participant_id in ticket.get("participants", []):
        if participant_id in sent_to:
            continue
        try:
            member = await guild.fetch_member(int(participant_id))
        except (discord.NotFound, discord.Forbidden, discord.HTTPException) as error:
            print(
                f"Não foi possível localizar o participante {participant_id} "
                f"para pedir avaliação: {error}"
            )
            continue
        embed = discord.Embed(
            title="⭐ Avalie a intermediação",
            description=(
                "Sua negociação foi concluída. Escolha uma nota de 1 a 5 "
                "estrelas e deixe um comentário, se quiser."
            ),
            color=int(guild_data.get("vouch_color", 0x9B59B6)),
        )
        embed.add_field(
            name="Intermediador",
            value=f"<@{ticket['middleman_id']}>",
            inline=True,
        )
        embed.add_field(
            name="Valor",
            value=f"{int(ticket['amount']):,} coins".replace(",", "."),
            inline=True,
        )
        try:
            await member.send(
                embed=embed,
                view=MiddlemanEvaluationView(
                    guild.id,
                    int(ticket["channel_id"]),
                    member.id,
                    int(ticket["middleman_id"]),
                ),
            )
        except (discord.Forbidden, discord.HTTPException) as error:
            print(
                f"Não foi possível enviar pedido de avaliação ao participante "
                f"{participant_id} do ticket {ticket['channel_id']}: {error}"
            )
            continue
        sent_to.add(member.id)
        ticket["evaluation_requests_sent"] = sorted(sent_to)
        save_data()


async def send_completion_notifications(
    client: discord.Client,
    guild: discord.Guild,
    ticket: dict,
):
    if not ticket.get("vouch_message_id"):
        await send_completion_vouch(client, guild, ticket)
    await send_middleman_evaluation_requests(client, guild, ticket)


def setup(bot: discord.Client):
    @bot.tree.command(
        name="middleman-configurar",
        description="Configura embed, categoria e taxa dos tickets de intermediação",
    )
    @app_commands.describe(
        titulo="Título do painel",
        descricao="Descrição do painel",
        cor="Cor hexadecimal de 6 dígitos, por exemplo 5865F2",
        taxa_coins="Taxa fixa por negociação, em coins",
        categoria="Categoria em que os tickets serão criados",
        canal_vouch="Canal em que o bot publicará os vouches concluídos",
        canal_avaliacoes="Canal separado para publicar as avaliações recebidas",
        cor_vouch="Cor hexadecimal de 6 dígitos para os vouches e avaliações",
    )
    async def middleman_configurar(
        interaction: discord.Interaction,
        titulo: str | None = None,
        descricao: str | None = None,
        cor: str | None = None,
        taxa_coins: app_commands.Range[int, 0, 2147483647] | None = None,
        categoria: discord.CategoryChannel | None = None,
        canal_vouch: discord.TextChannel | None = None,
        canal_avaliacoes: discord.TextChannel | None = None,
        cor_vouch: str | None = None,
    ):
        if interaction.guild is None or not is_admin(interaction):
            await interaction.response.send_message(
                "Somente administradores podem configurar a intermediação.",
                ephemeral=True,
            )
            return
        if all(value is None for value in (
            titulo, descricao, cor, taxa_coins, categoria,
            canal_vouch, canal_avaliacoes, cor_vouch,
        )):
            await interaction.response.send_message(
                "Informe pelo menos uma configuração para alterar.", ephemeral=True
            )
            return
        cleaned_vouch_color = None
        if cor_vouch is not None:
            cleaned_vouch_color = cor_vouch.strip().removeprefix("#")
            if not re.fullmatch(r"[0-9a-fA-F]{6}", cleaned_vouch_color):
                await interaction.response.send_message(
                    "A cor do vouch deve ter 6 caracteres hexadecimais, "
                    "por exemplo 9B59B6.",
                    ephemeral=True,
                )
                return
        config = get_guild_data(interaction.guild.id)
        if titulo is not None:
            if not titulo.strip() or len(titulo) > 256:
                await interaction.response.send_message(
                    "O título deve ter de 1 a 256 caracteres.", ephemeral=True
                )
                return
            config["embed_title"] = titulo.strip()
        if descricao is not None:
            if len(descricao) > 4096:
                await interaction.response.send_message(
                    "A descrição deve ter no máximo 4096 caracteres.", ephemeral=True
                )
                return
            config["embed_description"] = descricao
        if cor is not None:
            cleaned = cor.strip().removeprefix("#")
            if not re.fullmatch(r"[0-9a-fA-F]{6}", cleaned):
                await interaction.response.send_message(
                    "Informe uma cor hexadecimal de seis dígitos, como 5865F2.",
                    ephemeral=True,
                )
                return
            config["embed_color"] = int(cleaned, 16)
        if taxa_coins is not None:
            config["fee_coins"] = taxa_coins
        if categoria is not None:
            config["category_id"] = categoria.id
        if canal_vouch is not None:
            config["vouch_channel_id"] = canal_vouch.id
        if canal_avaliacoes is not None:
            config["evaluation_channel_id"] = canal_avaliacoes.id
        if cleaned_vouch_color is not None:
            config["vouch_color"] = int(cleaned_vouch_color, 16)
        save_data()
        await interaction.response.send_message(
            "Configurações da intermediação, vouches e avaliações salvas.",
            ephemeral=True,
        )

    @bot.tree.command(
        name="middleman-painel",
        description="Publica o painel para abrir tickets de intermediação",
    )
    async def middleman_painel(
        interaction: discord.Interaction, canal: discord.TextChannel
    ):
        if interaction.guild is None or not is_admin(interaction):
            await interaction.response.send_message(
                "Somente administradores podem publicar o painel.", ephemeral=True
            )
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        config = get_guild_data(interaction.guild.id)
        message = await canal.send(
            embed=panel_embed(interaction.guild.id), view=MiddlemanPanelView()
        )
        config["panel_channel_id"] = canal.id
        config["panel_message_id"] = message.id
        save_data()
        await interaction.edit_original_response(
            content=f"Painel de intermediação publicado em {canal.mention}."
        )

    @bot.tree.command(
        name="middleman-cadastrar",
        description="Cadastra um membro como intermediador",
    )
    async def middleman_cadastrar(
        interaction: discord.Interaction, membro: discord.Member
    ):
        if interaction.guild is None or not is_admin(interaction):
            await interaction.response.send_message(
                "Somente administradores podem cadastrar intermediadores.",
                ephemeral=True,
            )
            return
        config = get_guild_data(interaction.guild.id)
        if membro.id in config["intermediaries"]:
            await interaction.response.send_message(
                f"{membro.mention} já está cadastrado como intermediador.",
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        config["intermediaries"].append(membro.id)
        save_data()
        for channel_id, ticket in config["tickets"].items():
            channel = interaction.guild.get_channel(int(channel_id))
            if not isinstance(channel, discord.TextChannel):
                continue
            visible = ticket.get("status") in ("ready", "claimed", "paid")
            await channel.set_permissions(
                membro,
                view_channel=visible,
                send_messages=visible,
                read_message_history=visible,
            )
        await interaction.edit_original_response(
            content=f"{membro.mention} cadastrado como intermediador."
        )

    @bot.tree.command(
        name="middleman-descadastrar",
        description="Remove um membro da lista de intermediadores",
    )
    async def middleman_descadastrar(
        interaction: discord.Interaction, membro: discord.Member
    ):
        if interaction.guild is None or not is_admin(interaction):
            await interaction.response.send_message(
                "Somente administradores podem remover intermediadores.",
                ephemeral=True,
            )
            return
        config = get_guild_data(interaction.guild.id)
        if membro.id not in config["intermediaries"]:
            await interaction.response.send_message(
                f"{membro.mention} não está cadastrado como intermediador.",
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        config["intermediaries"].remove(membro.id)
        save_data()
        for channel_id, ticket in config["tickets"].items():
            if ticket.get("middleman_id") == membro.id:
                continue
            channel = interaction.guild.get_channel(int(channel_id))
            if not isinstance(channel, discord.TextChannel):
                continue
            await channel.set_permissions(
                membro,
                view_channel=False,
                send_messages=False,
                read_message_history=False,
            )
        await interaction.edit_original_response(
            content=f"{membro.mention} removido da lista de intermediadores."
        )

    return {
        "middleman_configurar": middleman_configurar,
        "middleman_painel": middleman_painel,
        "middleman_cadastrar": middleman_cadastrar,
        "middleman_descadastrar": middleman_descadastrar,
    }


async def register_persistent_views(bot: discord.Client):
    bot.add_view(MiddlemanPanelView())
    bot.add_view(MiddlemanTicketView())
    for guild_id, guild_data in DATA["guilds"].items():
        guild = bot.get_guild(int(guild_id))
        if guild is None:
            continue
        for channel_id, ticket in guild_data.get("tickets", {}).items():
            channel = guild.get_channel(int(channel_id))
            if not isinstance(channel, discord.TextChannel):
                continue
            try:
                await refresh_ticket(guild, channel, ticket)
            except discord.NotFound:
                print(f"Ticket de intermediação {channel_id} não foi encontrado.")
            except (discord.Forbidden, discord.HTTPException) as error:
                print(
                    f"Não foi possível atualizar o ticket de intermediação "
                    f"{channel_id}: {error}"
                )
