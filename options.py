import json
import os

import adsk.core
import adsk.fusion

from . import ui

APP_PATH = os.path.dirname(os.path.abspath(__file__))

class DynamicSizeType:
    FIXED_NOTCH_SIZE = 'fixed notch size'
    FIXED_FINGER_SIZE = 'fixed finger size'
    EQUAL_NOTCH_AND_FINGER_SIZE = 'equal notch and finger size'

class PlacementType:
    FINGERS_OUTSIDE = 'fingers outside'
    NOTCHES_OUTSIDE = 'notches outside'
    SAME_NUMBER_START_FINGER = 'same number of fingers and notches (start with finger)'
    SAME_NUMBER_START_NOTCH = 'same number of fingers and notches (start with notch)'

class FusionExpression(object):
    def __init__(self, expression, unitsManager=None):
        self._expression = expression
        self._unitsManager = unitsManager

    @property
    def expression(self):
        return self._expression

    @expression.setter
    def expression(self, value):
        self._expression = value

    def _getUnitsManager(self):
        if self._unitsManager is not None:
            return self._unitsManager
        return adsk.core.Application.get().activeProduct.unitsManager

    @property
    def value(self):
        unitsManager = self._getUnitsManager()
        return unitsManager.evaluateExpression(self._expression)

    @property
    def isValid(self):
        unitsManager = self._getUnitsManager()
        return unitsManager.isValidExpression(self._expression, unitsManager.defaultLengthUnits)


class CustomFeatureStoredValues(object):
    def __init__(self, dependencies, parameters, namedValues):
        self.dependencies = dependencies
        self.parameters = parameters
        self.namedValues = namedValues

    def applyToCustomFeatureInput(self, customFeatureInput):
        for name, (displayName, valueInput, units) in self.parameters.items():
            customFeatureInput.addCustomParameter(name, displayName, valueInput, units)
        for name, entity in self.dependencies.items():
            customFeatureInput.addDependency(name, entity)

    def applyToCustomFeature(self, customFeature):
        for name, (_, valueInput, _) in self.parameters.items():
            param = customFeature.parameters.itemById(name)
            if param is not None:
                if valueInput.stringValue != '':
                    param.expression = valueInput.stringValue
                else:
                    param.value = valueInput.realValue

        customFeature.dependencies.deleteAll()
        for name, entity in self.dependencies.items():
            customFeature.dependencies.add(name, entity)

        self.applyNamedValues(customFeature)

    def applyNamedValues(self, customFeature):
        for name, value in self.namedValues.items():
            customFeature.customNamedValues.addOrSetValue(name, value)


# Fusion distinguishes three types of parameters:
#  (1) Entities (objects in the design) are saved as dependencies.
#  (2) Values (numerical parameters, booleans?) are saved as custom parameters.
#  (3) Settings (choices in select boxes) are saved as named values.
# We want to keep track of all of them and store default values for values and settings.
class FingerJointFeatureInput(object):
    DEFAULTS_FILENAME = os.path.join(APP_PATH, 'defaults.json')
    DEFAULTS_DATA = {}

    def __init__(self, unitsManager=None):
        self.unitsManager = unitsManager or adsk.core.Application.get().activeProduct.unitsManager
        # Entities
        self.body0 = None
        self.body1 = None
        self.direction = None
        # Settings
        self.dynamicSizeType = DynamicSizeType.EQUAL_NOTCH_AND_FINGER_SIZE
        self.placementType = PlacementType.FINGERS_OUTSIDE
        # Values
        self.isNumberOfFingersFixed = False
        self.fixedFingerSize = FusionExpression("20 mm", self.unitsManager)
        self.fixedNotchSize = FusionExpression("20 mm", self.unitsManager)
        self.minFingerSize = FusionExpression("20 mm", self.unitsManager)
        self.minNotchSize = FusionExpression("20 mm", self.unitsManager)
        self.fixedNumFingers = 3
        self.gap = FusionExpression("0 mm", self.unitsManager)
        self.gapToPart = FusionExpression("0 mm", self.unitsManager)
        self.isPreviewEnabled = True
        self.readDefaults()

    def writeDefaults(self):
        defaultData = {
            'dynamicSizeType': self.dynamicSizeType,
            'placementType': self.placementType,
            'isNumberOfFingersFixed': self.isNumberOfFingersFixed,
            'fixedFingerSize': self.fixedFingerSize.expression,
            'fixedNotchSize': self.fixedNotchSize.expression,
            'minFingerSize': self.minFingerSize.expression,
            'minNotchSize': self.minNotchSize.expression,
            'fixedNumFingers': self.fixedNumFingers,
            'gap': self.gap.expression,
            'gapToPart': self.gapToPart.expression,
            'isPreviewEnabled': self.isPreviewEnabled,
        }
        with open(self.DEFAULTS_FILENAME, 'w', encoding='UTF-8') as json_file:
            json.dump(defaultData, json_file, ensure_ascii=False)
    
    def readDefaults(self):
        def expressionOrDefault(value, default):
            expression = FusionExpression(value, self.unitsManager)
            if value and expression.isValid:
                return expression
            else:
                return default

        if not os.path.isfile(self.DEFAULTS_FILENAME):
            return
        with open(self.DEFAULTS_FILENAME, 'r', encoding='UTF-8') as json_file:
            try:
                defaultData = json.load(json_file)
            except ValueError:
                ui.reportError('Cannot read default options. Invalid JSON in "%s":' % self.DEFAULTS_FILENAME)

        self.dynamicSizeType = defaultData.get('dynamicSizeType', self.dynamicSizeType)
        self.placementType = defaultData.get('placementType', self.placementType)
        self.isNumberOfFingersFixed = defaultData.get('isNumberOfFingersFixed', self.isNumberOfFingersFixed)
        self.fixedFingerSize = expressionOrDefault(defaultData.get('fixedFingerSize'), self.fixedFingerSize)
        self.fixedNotchSize = expressionOrDefault(defaultData.get('fixedNotchSize'), self.fixedNotchSize)
        self.minFingerSize = expressionOrDefault(defaultData.get('minFingerSize'), self.minFingerSize)
        self.minNotchSize = expressionOrDefault(defaultData.get('minNotchSize'), self.minNotchSize)
        self.fixedNumFingers = defaultData.get('fixedNumFingers', self.fixedNumFingers)
        self.gap = expressionOrDefault(defaultData.get('gap'), self.gap)
        self.gapToPart = expressionOrDefault(defaultData.get('gapToPart'), self.gapToPart)
        self.isPreviewEnabled = defaultData.get('isPreviewEnabled', self.isPreviewEnabled)

    def toCustomFeatureStoredValues(self, unitsManager):
        """Collect dependencies, parameters, and named values for custom features.

        Some values are applied before `customFeatures.add()` (dependencies + params)
        while named values have to be applied afterwards on the created feature.
        """
        lengthUnits = unitsManager.defaultLengthUnits

        parameters = {
            'fixedFingerSize': ('fixedFingerSize', adsk.core.ValueInput.createByString(self.fixedFingerSize.expression), lengthUnits),
            'fixedNotchSize': ('fixedNotchSize', adsk.core.ValueInput.createByString(self.fixedNotchSize.expression), lengthUnits),
            'minFingerSize': ('minFingerSize', adsk.core.ValueInput.createByString(self.minFingerSize.expression), lengthUnits),
            'minNotchSize': ('minNotchSize', adsk.core.ValueInput.createByString(self.minNotchSize.expression), lengthUnits),
            'gap': ('gap', adsk.core.ValueInput.createByString(self.gap.expression), lengthUnits),
            'gapToPart': ('gapToPart', adsk.core.ValueInput.createByString(self.gapToPart.expression), lengthUnits),
            'fixedNumFingers': (
                'Number of Fingers',
                adsk.core.ValueInput.createByReal(float(self.fixedNumFingers)),
                ''),
        }

        dependencies = {}
        if self.body0 is not None:
            dependencies['body0'] = self.body0
            for i in range(self.body0.faces.count):
                dependencies['body0Face{}'.format(i)] = self.body0.faces.item(i)
        if self.body1 is not None:
            dependencies['body1'] = self.body1
            for i in range(self.body1.faces.count):
                dependencies['body1Face{}'.format(i)] = self.body1.faces.item(i)
        if self.direction is not None:
            dependencies['direction'] = self.direction

        namedValues = {
            'dynamicSizeType': self.dynamicSizeType,
            'placementType': self.placementType,
            'isNumberOfFingersFixed': str(self.isNumberOfFingersFixed),
        }
        if self.body0 is not None:
            namedValues['body0Token'] = self.body0.entityToken
        if self.body1 is not None:
            namedValues['body1Token'] = self.body1.entityToken
        if self.direction is not None:
            namedValues['directionToken'] = self.direction.entityToken

        return CustomFeatureStoredValues(dependencies, parameters, namedValues)

    @classmethod
    def fromCustomFeature(cls, feature):
        """Create a FingerJointFeatureInput from a stored custom feature."""
        unitsManager = adsk.core.Application.get().activeProduct.unitsManager
        inputs = cls(unitsManager=unitsManager)  # Sets defaults including reading from defaults file.
        # Rehydrating from a feature should not carry over the persisted
        # "show preview" default from previous create/edit sessions.
        inputs.isPreviewEnabled = False

        # Read entity dependencies.
        body0Dep = feature.dependencies.itemById('body0')
        if body0Dep is not None:
            inputs.body0 = body0Dep.entity
        body1Dep = feature.dependencies.itemById('body1')
        if body1Dep is not None:
            inputs.body1 = body1Dep.entity
        directionDep = feature.dependencies.itemById('direction')
        if directionDep is not None:
            inputs.direction = directionDep.entity

        # Read custom parameters (numeric).
        fixedFingerSizeParam = feature.parameters.itemById('fixedFingerSize')
        if fixedFingerSizeParam is not None:
            inputs.fixedFingerSize = FusionExpression(fixedFingerSizeParam.expression, inputs.unitsManager)
        fixedNotchSizeParam = feature.parameters.itemById('fixedNotchSize')
        if fixedNotchSizeParam is not None:
            inputs.fixedNotchSize = FusionExpression(fixedNotchSizeParam.expression, inputs.unitsManager)
        minFingerSizeParam = feature.parameters.itemById('minFingerSize')
        if minFingerSizeParam is not None:
            inputs.minFingerSize = FusionExpression(minFingerSizeParam.expression, inputs.unitsManager)
        minNotchSizeParam = feature.parameters.itemById('minNotchSize')
        if minNotchSizeParam is not None:
            inputs.minNotchSize = FusionExpression(minNotchSizeParam.expression, inputs.unitsManager)
        gapParam = feature.parameters.itemById('gap')
        if gapParam is not None:
            inputs.gap = FusionExpression(gapParam.expression, inputs.unitsManager)
        gapToPartParam = feature.parameters.itemById('gapToPart')
        if gapToPartParam is not None:
            inputs.gapToPart = FusionExpression(gapToPartParam.expression, inputs.unitsManager)

        param = feature.parameters.itemById('fixedNumFingers')
        if param is not None:
            inputs.fixedNumFingers = int(round(param.value))

        # Read named values (enums and bools).
        def namedValue(name):
            try:
                return feature.customNamedValues.value(name)
            except RuntimeError:
                return None

        dynamicSizeType = namedValue('dynamicSizeType')
        if dynamicSizeType is not None:
            inputs.dynamicSizeType = dynamicSizeType
        placementType = namedValue('placementType')
        if placementType is not None:
            inputs.placementType = placementType
        isFixed = namedValue('isNumberOfFingersFixed')
        if isFixed is not None:
            inputs.isNumberOfFingersFixed = isFixed == 'True'

        return inputs

