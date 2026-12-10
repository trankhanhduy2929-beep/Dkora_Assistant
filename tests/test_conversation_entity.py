"""Tests for the conversation entity declaration."""

from __future__ import annotations

import pytest

# The HA conversation component needs these optional runtime libraries;
# skip cleanly on minimal test environments that do not ship them.
pytest.importorskip("hassil")
pytest.importorskip("gazetteer_matcher")

from homeassistant.components.conversation import ConversationEntityFeature

from custom_components.xiaozhi_cloud.conversation import (
    XiaozhiConversationEntity,
)


def test_advertises_control_feature() -> None:
    """Assist must see this agent as able to control the home.

    Without the CONTROL feature the Assist UI shows "This assistant cannot
    control your home" even when the pipeline is configured correctly.

    HA turns ``_attr_*`` class attributes into descriptors, so the value is
    read through an instance rather than the class.
    """
    entity = object.__new__(XiaozhiConversationEntity)
    assert entity.supported_features & ConversationEntityFeature.CONTROL
