# Author: Florian Pommerening
# Description: An Add-In for making finger joints.

# Select two overlapping bodies and a direction. The overlap is cut along the
# direction multiple times resulting in the individual fingers/notches. We
# then remove every second finger from the first body and the other fingers
# from the second body. The remaining bodies then do not overlap anymore.

# Some inspiration was taken from the dogbone add-in developed by Peter
# Ludikar, Gary Singer, Patrick Rainsberry, David Liu, and Casey Rogers.

import adsk.core
import adsk.fusion
import traceback

from . import commands
from . import options
from . import ui
from . import geometry

# Global variable to hold the add-in (created in run(), destroyed in stop())
addIn = None

# Guard flag: prevents the compute handler from firing while we are
# creating or updating the custom feature ourselves.
_computeDisabled = False

# The create command receives the custom feature definition from the add-in.

# Custom event used to advance the timeline marker past the custom feature
# after onCompute returns.  Inside onCompute, timeline.markerPosition is
# frozen by Fusion and rollTo calls do not move the display marker for
# history-edit-triggered computes.  Firing a custom event defers the advance
# until after Fusion has finished its own post-compute state management.
ADVANCE_EVENT_ID = 'fpFingerJoints_advanceTimeline'
_pendingAdvanceIndex = None  # timeline index to roll past after compute


def currentTimelineObject():
    design = adsk.fusion.Design.cast(adsk.core.Application.get().activeProduct)
    timeline = design.timeline
    return timeline[timeline.markerPosition - 1]


class TimelineAdvanceHandler(adsk.core.CustomEventHandler):
    """Deferred handler that advances the timeline marker past the custom feature."""
    def __init__(self):
        super().__init__()

    def notify(self, args):
        global _pendingAdvanceIndex, _computeDisabled
        target = _pendingAdvanceIndex
        _pendingAdvanceIndex = None
        if target is None or _computeDisabled:
            return
        try:
            design = adsk.fusion.Design.cast(adsk.core.Application.get().activeProduct)
            if design is None:
                return
            timeline = design.timeline
            if timeline.markerPosition <= target:
                _computeDisabled = True
                try:
                    timeline[target].rollTo(rollBefore=False)
                finally:
                    _computeDisabled = False
        except Exception:
            ui.reportError('TimelineAdvanceHandler failed', True)


def createBaseFeature(parentComponent, bRepBody, name):
    feature = parentComponent.features.baseFeatures.add()
    feature.startEdit()
    parentComponent.bRepBodies.add(bRepBody, feature)
    feature.name = name
    feature.finishEdit()
    return feature

def createCutFeature(parentComponent, targetBody, toolBodyFeature):
    toolBodies = adsk.core.ObjectCollection.create()
    assert(toolBodyFeature.bodies.count == 1)
    toolBodies.add(toolBodyFeature.bodies.item(0))
    cutInput = parentComponent.features.combineFeatures.createInput(targetBody, toolBodies)
    cutInput.operation = adsk.fusion.FeatureOperations.CutFeatureOperation
    cutInput.isNewComponent = False
    cutFeature = parentComponent.features.combineFeatures.add(cutInput)
    return cutFeature


def onCompute(eventArgs):
    """Compute handler: recomputes the finger joint when upstream geometry changes."""
    try:
        _onComputeImpl(eventArgs)
    except Exception:
        ui.reportError('onCompute failed', True)
        raise


def _onComputeImpl(eventArgs):
    global _computeDisabled, _pendingAdvanceIndex
    if _computeDisabled:
        return

    customFeature = eventArgs.customFeature

    # Save the timeline index we want the marker to end up at after compute.
    # timeline.markerPosition is frozen by Fusion during onCompute, so we
    # cannot advance the marker here — instead we fire a custom event that
    # runs after Fusion finishes its own post-compute state management.
    savedTimelineObject = currentTimelineObject()
    targetIndex = savedTimelineObject.index  # = customFeature.timelineObject.index

    # Roll to before the custom feature to read its stored parameters.
    customFeature.timelineObject.rollTo(rollBefore=True)
    inputs = options.FingerJointFeatureInput.fromCustomFeature(customFeature)
    features = list(customFeature.features)  # [base0, cut0, base1, cut1]
    customFeature.setStartAndEndFeatures(None, None)

    # Roll to after the custom feature so child features are in scope.
    customFeature.timelineObject.rollTo(rollBefore=False)

    toolBodies = geometry.createToolBodies(inputs)

    if toolBodies != True and toolBodies != False:
        toolBody0, toolBody1 = toolBodies

        # Update the two base features with new tool bodies.
        # Must roll to after each base feature before startEdit().
        base0Feature = adsk.fusion.BaseFeature.cast(features[0])
        base0Feature.timelineObject.rollTo(rollBefore=False)
        base0Feature.startEdit()
        base0Feature.updateBody(base0Feature.bodies.item(0), toolBody0)
        base0Feature.finishEdit()

        base1Feature = adsk.fusion.BaseFeature.cast(features[2])
        base1Feature.timelineObject.rollTo(rollBefore=False)
        base1Feature.startEdit()
        base1Feature.updateBody(base1Feature.bodies.item(0), toolBody1)
        base1Feature.finishEdit()

    # Re-wrap the child features inside the custom feature.
    customFeature.timelineObject.rollTo(rollBefore=True)
    customFeature.setStartAndEndFeatures(features[0], features[-1])
    customFeature.timelineObject.rollTo(rollBefore=False)

    # Schedule a deferred advance of the timeline marker past this feature.
    # This handles history-edit-triggered computes where Fusion leaves the
    # marker before the custom feature after onCompute returns.
    _pendingAdvanceIndex = targetIndex
    adsk.core.Application.get().fireCustomEvent(ADVANCE_EVENT_ID, '')


def updateCustomFeature(inputs, customFeature, toolBody0, toolBody1):
    """Update an existing custom feature's stored params and child features.

    Assumes _computeDisabled is already True when called.
    """
    # Roll to before the custom feature to update stored params.
    customFeature.timelineObject.rollTo(rollBefore=True)

    # Update custom parameters (numeric expressions).
    fixedFingerSizeParam = customFeature.parameters.itemById('fixedFingerSize')
    if fixedFingerSizeParam is not None:
        fixedFingerSizeParam.expression = inputs.fixedFingerSize.expression
    fixedNotchSizeParam = customFeature.parameters.itemById('fixedNotchSize')
    if fixedNotchSizeParam is not None:
        fixedNotchSizeParam.expression = inputs.fixedNotchSize.expression
    minFingerSizeParam = customFeature.parameters.itemById('minFingerSize')
    if minFingerSizeParam is not None:
        minFingerSizeParam.expression = inputs.minFingerSize.expression
    minNotchSizeParam = customFeature.parameters.itemById('minNotchSize')
    if minNotchSizeParam is not None:
        minNotchSizeParam.expression = inputs.minNotchSize.expression
    gapParam = customFeature.parameters.itemById('gap')
    if gapParam is not None:
        gapParam.expression = inputs.gap.expression
    gapToPartParam = customFeature.parameters.itemById('gapToPart')
    if gapToPartParam is not None:
        gapToPartParam.expression = inputs.gapToPart.expression

    numFingersParam = customFeature.parameters.itemById('fixedNumFingers')
    if numFingersParam is not None:
        numFingersParam.expression = str(inputs.fixedNumFingers)

    # Update named values (enums and bools).
    customFeature.customNamedValues.addOrSetValue('dynamicSizeType', inputs.dynamicSizeType)
    customFeature.customNamedValues.addOrSetValue('placementType', inputs.placementType)
    customFeature.customNamedValues.addOrSetValue('isNumberOfFingersFixed', str(inputs.isNumberOfFingersFixed))

    # Replace all dependencies.
    customFeature.dependencies.deleteAll()
    if inputs.body0 is not None:
        customFeature.dependencies.add('body0', inputs.body0)
        customFeature.customNamedValues.addOrSetValue('body0Token', inputs.body0.entityToken)
        for i in range(inputs.body0.faces.count):
            customFeature.dependencies.add('body0Face{}'.format(i), inputs.body0.faces.item(i))
    if inputs.body1 is not None:
        customFeature.dependencies.add('body1', inputs.body1)
        customFeature.customNamedValues.addOrSetValue('body1Token', inputs.body1.entityToken)
        for i in range(inputs.body1.faces.count):
            customFeature.dependencies.add('body1Face{}'.format(i), inputs.body1.faces.item(i))
    if inputs.direction is not None:
        customFeature.dependencies.add('direction', inputs.direction)
        customFeature.customNamedValues.addOrSetValue('directionToken', inputs.direction.entityToken)

    # Roll before to capture the current child features and unwrap.
    customFeature.timelineObject.rollTo(rollBefore=True)
    features = list(customFeature.features)
    customFeature.setStartAndEndFeatures(None, None)

    # Roll after so child features are in scope for editing.
    customFeature.timelineObject.rollTo(rollBefore=False)

    # Update the two base features with new tool bodies.
    # Must roll to after each base feature before startEdit().
    base0Feature = adsk.fusion.BaseFeature.cast(features[0])
    base0Feature.timelineObject.rollTo(rollBefore=False)
    base0Feature.startEdit()
    base0Feature.updateBody(base0Feature.bodies.item(0), toolBody0)
    base0Feature.finishEdit()

    base1Feature = adsk.fusion.BaseFeature.cast(features[2])
    base1Feature.timelineObject.rollTo(rollBefore=False)
    base1Feature.startEdit()
    base1Feature.updateBody(base1Feature.bodies.item(0), toolBody1)
    base1Feature.finishEdit()

    # Re-wrap child features inside the custom feature.
    customFeature.timelineObject.rollTo(rollBefore=True)
    customFeature.setStartAndEndFeatures(features[0], features[-1])
    customFeature.timelineObject.rollTo(rollBefore=False)


class CreateFingerJointCommand(commands.RunningCommandBase):
    CUSTOM_FEATURE_DEF = None

    def __init__(self, args: adsk.core.CommandCreatedEventArgs):
        super(CreateFingerJointCommand, self).__init__(args)
        defaults = options.FingerJointFeatureInput()
        self.ui = ui.FingerJointUI(args.command.commandInputs, defaults)
        self.last_used_inputs = defaults

    def onInputChanged(self, args: adsk.core.InputChangedEventArgs):
        self.ui.updateVisibility()
        self.ui.focusNextSelectionInput()

    def onValidate(self, args: adsk.core.ValidateInputsEventArgs):
        args.areInputsValid = self.ui.areInputsValid()

    def onExecutePreview(self, args: adsk.core.CommandEventArgs):
        if self.ui.isPreviewEnabled():
            if self.doExecute():
                args.isValidResult = True
                self.ui.setInputErrorMessage('')
            else:
                self.ui.setInputErrorMessage('Finger joints could not be completed. Try selecting overlapping bodies and double-check the dimensions.')

    def onExecute(self, args: adsk.core.CommandEventArgs):
        # We split onExecute and doExecute here so we can re-use the main functionality in
        # onExecutePreview where we have to react differently to errors.
        if not self.doExecute():
            args.executeFailed = True
            args.executeFailedMessage = 'Finger joints could not be completed. Try selecting overlapping bodies and double-check the dimensions.'

    def doExecute(self):
        inputs = self.ui.createInputs()
        self.last_used_inputs = inputs
        toolBodies = geometry.createToolBodies(inputs)
        if toolBodies == True:
            # No cut is neccessary (bodies do not overlap).
            return True
        elif toolBodies == False:
            # No cut is possible (e.g., because of invalid inputs).
            return False
        else:
            self.createCustomFeature(inputs, *toolBodies)
            return True

    def createCustomFeature(self, inputs, toolBody0, toolBody1):
        global _computeDisabled
        app = adsk.core.Application.get()
        activeComponent = app.activeProduct.activeComponent
        design = adsk.fusion.Design.cast(app.activeProduct)

        # Temporarily switch to parametric design.
        previousDesignType = design.designType
        design.designType = adsk.fusion.DesignTypes.ParametricDesignType

        _computeDisabled = True
        try:
            customFeatures = activeComponent.features.customFeatures
            if self.CUSTOM_FEATURE_DEF is None:
                raise RuntimeError('Custom feature definition is not initialized.')
            customFeatureInput = customFeatures.createInput(self.CUSTOM_FEATURE_DEF)

            # Collect and apply values in the required two phases.
            storedValues = inputs.toCustomFeatureStoredValues(design.unitsManager)
            storedValues.applyToCustomFeatureInput(customFeatureInput)

            # Create the custom feature shell.
            customFeature = customFeatures.add(customFeatureInput)

            # Set named values (enums, bools, entity tokens) on the feature.
            storedValues.applyNamedValues(customFeature)

            # Create the 4 child features.
            tool0Feature = createBaseFeature(activeComponent, toolBody0, "tool0")
            createCutFeature(activeComponent, inputs.body0, tool0Feature)
            tool1Feature = createBaseFeature(activeComponent, toolBody1, "tool1")
            cut1Feature = createCutFeature(activeComponent, inputs.body1, tool1Feature)

            # Wrap the child features inside the custom feature.
            customFeature.timelineObject.rollTo(rollBefore=True)
            customFeature.setStartAndEndFeatures(tool0Feature, cut1Feature)
            customFeature.timelineObject.rollTo(rollBefore=False)
        finally:
            _computeDisabled = False
            design.designType = previousDesignType

    def onDestroy(self, args: adsk.core.CommandEventArgs):
        super(CreateFingerJointCommand, self).onDestroy(args)
        if args.terminationReason == adsk.core.CommandTerminationReason.CompletedTerminationReason:
            self.last_used_inputs.writeDefaults()


class EditFingerJointCommand(commands.RunningCommandBase):
    def __init__(self, args: adsk.core.CommandCreatedEventArgs):
        super(EditFingerJointCommand, self).__init__(args)
        app = adsk.core.Application.get()
        self.customFeature = adsk.fusion.CustomFeature.cast(
            app.userInterface.activeSelections[0].entity)
        self._savedTimelineObject = None

        # Read non-entity params now to populate UI defaults.
        # Entity deps (body0/body1/direction) may be None here if the
        # timeline isn't rolled yet — they're populated in onActivate.
        featureInputs = options.FingerJointFeatureInput.fromCustomFeature(self.customFeature)
        self.ui = ui.FingerJointUI(args.command.commandInputs, featureInputs)
        self.last_used_inputs = featureInputs

    def onActivate(self, args: adsk.core.CommandEventArgs):
        cmd = args.command
        self._savedTimelineObject = currentTimelineObject()
        self.customFeature.timelineObject.rollTo(rollBefore=True)
        cmd.beginStep()

        # Re-read all params now that the timeline is positioned before the
        # feature — entity dependencies should be accessible.
        featureInputs = options.FingerJointFeatureInput.fromCustomFeature(self.customFeature)
        self.last_used_inputs = featureInputs

        # Populate selection inputs in activate, not in __init__:
        # dependencies are only reliably available after rolling before feature.
        self.ui.setSelections(featureInputs.body0, featureInputs.body1, featureInputs.direction)

        cmd.doExecutePreview()

    def onInputChanged(self, args: adsk.core.InputChangedEventArgs):
        self.ui.updateVisibility()
        self.ui.focusNextSelectionInput()

    def onValidate(self, args: adsk.core.ValidateInputsEventArgs):
        args.areInputsValid = self.ui.areInputsValid()

    def _applyInputsToFeature(self, inputs):
        global _computeDisabled
        if inputs.body0 is None or inputs.body1 is None or inputs.direction is None:
            return None

        toolBodies = geometry.createToolBodies(inputs)
        if toolBodies == True:
            # Bodies no longer overlap — nothing to update.
            return True
        elif toolBodies == False:
            return False
        else:
            toolBody0, toolBody1 = toolBodies
            _computeDisabled = True
            try:
                updateCustomFeature(inputs, self.customFeature, toolBody0, toolBody1)
            finally:
                _computeDisabled = False
            return True

    def onExecutePreview(self, args: adsk.core.CommandEventArgs):
        success = self._applyInputsToFeature(self.ui.createInputs())
        if success:
            args.isValidResult = True

    def onExecute(self, args: adsk.core.CommandEventArgs):
        inputs = self.ui.createInputs()
        self.last_used_inputs = inputs

        success = self._applyInputsToFeature(inputs)
        if success is False:
            args.executeFailed = True
            args.executeFailedMessage = 'Finger joints could not be updated.'

        # Restore the timeline position.
        if self._savedTimelineObject is not None:
            self._savedTimelineObject.rollTo(False)
            self._savedTimelineObject = None

    def onDestroy(self, args: adsk.core.CommandEventArgs):
        super(EditFingerJointCommand, self).onDestroy(args)
        # Restore the timeline if interrupted (e.g., user cancelled).
        if self._savedTimelineObject is not None:
            self._savedTimelineObject.rollTo(False)
            self._savedTimelineObject = None
        if args.terminationReason == adsk.core.CommandTerminationReason.CompletedTerminationReason:
            self.last_used_inputs.writeDefaults()


class FingerJointAddIn(commands.AddIn):
    COMMAND_ID = 'fpFingerJoints'
    FEATURE_NAME = 'Finger Joint'
    RESOURCE_FOLDER = 'resources/ui/command_button'
    CREATE_TOOLTIP='Creates a finger joint from the overlap of two bodies'
    EDIT_TOOLTIP='Edit finger joint'
    PANEL_NAME='SolidModifyPanel'
    RUNNING_CREATE_COMMAND_CLASS = CreateFingerJointCommand
    RUNNING_EDIT_COMMAND_CLASS = EditFingerJointCommand

    def __init__(self):
        super(FingerJointAddIn, self).__init__()
        self._computeHandler = commands.makeForwardingHandler(
            adsk.fusion.CustomFeatureEventHandler, onCompute)
        self._advanceHandler = TimelineAdvanceHandler()

    def addToUI(self):
        super(FingerJointAddIn, self).addToUI()
        self._customFeatureDef = adsk.fusion.CustomFeatureDefinition.create(
            self._getCustomFeatureDefinitionID(), self.FEATURE_NAME, self.RESOURCE_FOLDER)
        self._customFeatureDef.editCommandId = self._getEditButtonID()
        self._customFeatureDef.customFeatureCompute.add(self._computeHandler)
        CreateFingerJointCommand.CUSTOM_FEATURE_DEF = self._customFeatureDef
        app = adsk.core.Application.get()
        self._advanceEvent = app.registerCustomEvent(ADVANCE_EVENT_ID)
        self._advanceEvent.add(self._advanceHandler)

    def removeFromUI(self):
        super(FingerJointAddIn, self).removeFromUI()
        CreateFingerJointCommand.CUSTOM_FEATURE_DEF = None
        adsk.core.Application.get().unregisterCustomEvent(ADVANCE_EVENT_ID)


def run(context):
    global addIn
    try:
        if addIn is not None:
            stop({'IsApplicationClosing': False})
        addIn = FingerJointAddIn()
        addIn.addToUI()
    except:
        ui.reportError('Uncaught exception', True)


def stop(context):
    global addIn
    addIn.removeFromUI()
    addIn = None
