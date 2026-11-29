"""Tests for the commands the climate and cover entities send to the controller."""

from piqtec import CalendarState, CalendarType, IQtecConnectionError
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.iqtec.climate import PRESET_ANTIFREEZE, IqTecClimate
from custom_components.iqtec.const import CONF_CORRECTION_TIMEOUT, CONF_COVER_USE_SHORT_TILT, CONF_DISPLAY_TYPES, DOMAIN
from homeassistant.components.climate import (
    ATTR_CURRENT_TEMPERATURE,
    ATTR_HVAC_MODE,
    ATTR_PRESET_MODE,
    DOMAIN as CLIMATE_DOMAIN,
    PRESET_AWAY,
    SERVICE_SET_HVAC_MODE,
    SERVICE_SET_PRESET_MODE,
    ClimateEntity,
    HVACMode,
)
from homeassistant.components.cover import DOMAIN as COVER_DOMAIN, SERVICE_OPEN_COVER
from homeassistant.const import ATTR_ENTITY_ID, ATTR_TEMPERATURE, CONF_HOST
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from . import entity_id

# Addresses of the fake controller in conftest.py.
ROOM_MODE_ADDRESS = "1/3/3"
CORRECTION_STATUS_ADDRESS = "1/3/4"
CALENDAR_NUMBER_ADDRESS = "1/3/5"

ENTRY_DATA = {
    CONF_HOST: "iqtec.home",
    CONF_COVER_USE_SHORT_TILT: False,
    CONF_CORRECTION_TIMEOUT: 24,
}

CLIMATE = "climate.obyvak"
CALENDAR_PRESET = "(0) GeneralProfile"
BLIND_PRESET = "(1) Zaluzie"


async def setup_entry(hass: HomeAssistant, options: dict | None = None) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN, data=ENTRY_DATA, options=options or {}, unique_id="iqtec_platform_iqtec.home"
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def add_blind_calendar(calendars: dict[str, CalendarState], calendar_type=CalendarType.BLIND) -> None:
    """A second schedule the rooms have no use for."""
    calendars["_CALENDAR_01"] = CalendarState(name="Zaluzie", calendar_type=calendar_type)


def writes_since(mock_controller, count: int) -> list[list[tuple[str, str]]]:
    """The setters of every request made since the controller had ``count`` requests."""
    return [
        [(setter.path, setter.value) for setter in request.setters]
        for request in mock_controller.requests[count:]
        if request.setters
    ]


async def test_the_room_temperatures_are_reported(hass: HomeAssistant, mock_controller) -> None:
    """The measured and the requested temperature, in degrees Celsius as the controller has them."""
    await setup_entry(hass)

    attributes = hass.states.get(CLIMATE).attributes
    assert attributes[ATTR_CURRENT_TEMPERATURE] == 21.0
    assert attributes[ATTR_TEMPERATURE] == 20.5


@pytest.mark.skipif(
    not hasattr(ClimateEntity, "native_temperature_unit"),
    reason="Home Assistant before 2026.11 has no native temperature API to move to",
)
def test_no_deprecated_temperature_api_is_provided() -> None:
    """Home Assistant 2026.11 deprecated the climate temperature names without native_; 2027.11 drops them.

    Home Assistant warns about a class that defines any of them. Whatever it
    then rewrites in the class stays under the deprecated name too.
    """
    from homeassistant.helpers.deprecation import DeprecatedEntityAttr, DeprecatedEntityProperty

    deprecated = {
        name
        for name, member in vars(ClimateEntity).items()
        if isinstance(member, DeprecatedEntityAttr | DeprecatedEntityProperty)
    }
    assert "current_temperature" in deprecated
    assert sorted(deprecated & vars(IqTecClimate).keys()) == []


async def test_calendars_are_offered_as_presets_without_another_read(hass: HomeAssistant, mock_controller) -> None:
    """The presets come from the calendars already read; nothing else is asked of the controller."""
    await setup_entry(hass)

    presets = hass.states.get(CLIMATE).attributes["preset_modes"]
    assert CALENDAR_PRESET in presets
    assert hass.states.get(CLIMATE).attributes["preset_mode"] == CALENDAR_PRESET


async def test_only_temperature_calendars_are_offered_as_presets(
    hass: HomeAssistant, mock_controller, calendars
) -> None:
    """A blind schedule sets no room temperature, so it is not a preset."""
    add_blind_calendar(calendars)
    await setup_entry(hass)

    presets = hass.states.get(CLIMATE).attributes["preset_modes"]
    assert presets == [CALENDAR_PRESET, PRESET_AWAY, PRESET_ANTIFREEZE]


async def test_a_display_type_override_decides_which_calendars_are_presets(
    hass: HomeAssistant, mock_controller, calendars
) -> None:
    """The user's typing wins over data.xml, both ways round."""
    # The controller calls both temperature calendars; the user knows better.
    add_blind_calendar(calendars, calendar_type=CalendarType.TEMPERATURE)
    await setup_entry(hass, options={CONF_DISPLAY_TYPES: {"_CALENDAR_01": "ON_OFF"}})

    assert hass.states.get(CLIMATE).attributes["preset_modes"] == [CALENDAR_PRESET, PRESET_AWAY, PRESET_ANTIFREEZE]

    # And a calendar the controller mistypes is offered once the user says so.
    await hass.config_entries.async_unload(hass.config_entries.async_entries(DOMAIN)[0].entry_id)
    await hass.async_block_till_done()
    calendars["_CALENDAR_01"] = CalendarState(name="Zaluzie", calendar_type=CalendarType.BLIND)
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    hass.config_entries.async_update_entry(entry, options={CONF_DISPLAY_TYPES: {"_CALENDAR_01": "TEMPERATURE"}})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    presets = hass.states.get(CLIMATE).attributes["preset_modes"]
    assert presets == [CALENDAR_PRESET, BLIND_PRESET, PRESET_AWAY, PRESET_ANTIFREEZE]


async def test_the_calendar_in_use_is_listed_even_when_it_is_not_a_temperature_one(
    hass: HomeAssistant, mock_controller, calendars
) -> None:
    """What the entity reports is always in the list it offers."""
    add_blind_calendar(calendars)
    mock_controller.values[CALENDAR_NUMBER_ADDRESS] = "1"
    await setup_entry(hass)

    state = hass.states.get(CLIMATE)
    assert state.attributes["preset_mode"] == BLIND_PRESET
    assert state.attributes["preset_modes"] == [CALENDAR_PRESET, BLIND_PRESET, PRESET_AWAY, PRESET_ANTIFREEZE]


async def test_a_calendar_that_is_not_offered_is_refused(hass: HomeAssistant, mock_controller, calendars) -> None:
    """Home Assistant validates the preset against the list, so a blind schedule cannot be chosen."""
    add_blind_calendar(calendars)
    await setup_entry(hass)
    before = len(mock_controller.requests)

    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            CLIMATE_DOMAIN,
            SERVICE_SET_PRESET_MODE,
            {ATTR_ENTITY_ID: CLIMATE, ATTR_PRESET_MODE: BLIND_PRESET},
            blocking=True,
        )

    assert writes_since(mock_controller, before) == []


@pytest.mark.parametrize(
    ("hvac_mode", "correction"),
    [(HVACMode.HEAT, "3"), (HVACMode.AUTO, "0")],
)
async def test_mode_and_correction_are_written_together(
    hass: HomeAssistant, mock_controller, hvac_mode: HVACMode, correction: str
) -> None:
    """One request carries both variables, so no poll can see one changed without the other."""
    await setup_entry(hass)
    before = len(mock_controller.requests)

    await hass.services.async_call(
        CLIMATE_DOMAIN, SERVICE_SET_HVAC_MODE, {ATTR_ENTITY_ID: CLIMATE, ATTR_HVAC_MODE: hvac_mode}, blocking=True
    )
    await hass.async_block_till_done()

    assert writes_since(mock_controller, before) == [
        [(ROOM_MODE_ADDRESS, "0"), (CORRECTION_STATUS_ADDRESS, correction)]
    ]
    assert hass.states.get(CLIMATE).state == hvac_mode


async def test_a_calendar_preset_is_one_request(hass: HomeAssistant, mock_controller) -> None:
    """Choosing a calendar writes the mode and the calendar number in one go."""
    await setup_entry(hass)
    before = len(mock_controller.requests)

    await hass.services.async_call(
        CLIMATE_DOMAIN,
        SERVICE_SET_PRESET_MODE,
        {ATTR_ENTITY_ID: CLIMATE, ATTR_PRESET_MODE: CALENDAR_PRESET},
        blocking=True,
    )

    assert writes_since(mock_controller, before) == [[(ROOM_MODE_ADDRESS, "0"), (CALENDAR_NUMBER_ADDRESS, "0")]]


async def test_off_is_a_single_write(hass: HomeAssistant, mock_controller) -> None:
    """Switching off only touches the room mode."""
    await setup_entry(hass)
    before = len(mock_controller.requests)

    await hass.services.async_call(
        CLIMATE_DOMAIN, SERVICE_SET_HVAC_MODE, {ATTR_ENTITY_ID: CLIMATE, ATTR_HVAC_MODE: HVACMode.OFF}, blocking=True
    )

    assert writes_since(mock_controller, before) == [[(ROOM_MODE_ADDRESS, "3")]]
    assert hass.states.get(CLIMATE).state == HVACMode.OFF


async def test_a_controller_failure_is_reported_as_such(hass: HomeAssistant, mock_controller) -> None:
    """An unreachable controller surfaces as a Home Assistant error carrying piqtec's message."""
    entry = await setup_entry(hass)
    cover = entity_id(hass, "cover", entry, "R1_SUNBLIND_1")
    mock_controller.fail_with = IQtecConnectionError("Cannot reach iqtec.home: timed out")

    with pytest.raises(HomeAssistantError, match="timed out") as raised:
        await hass.services.async_call(COVER_DOMAIN, SERVICE_OPEN_COVER, {ATTR_ENTITY_ID: cover}, blocking=True)
    # The controller, not the caller, is at fault.
    assert not isinstance(raised.value, ServiceValidationError)

    with pytest.raises(HomeAssistantError, match="timed out"):
        await hass.services.async_call(
            CLIMATE_DOMAIN,
            SERVICE_SET_HVAC_MODE,
            {ATTR_ENTITY_ID: CLIMATE, ATTR_HVAC_MODE: HVACMode.HEAT},
            blocking=True,
        )
