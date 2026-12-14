// Runs on the pinned Native editor's UI thread alongside its existing handlers.
editorHandlers.circuitStateWithPower = args => {
  const state = circuitState(args);
  const countPorts = method('CIRCEXP.dll', '?GetPortCount@CiComponent@@', 'int', ['pointer']);
  const getPort = method('CIRCEXP.dll', '?GetPort@CiComponent@@QBEPAVCiPort@@H@Z', 'pointer', ['pointer', 'int']);
  const getAttribute = method('CIRCEXP.dll', '?GetAttribute@CiElement@@', 'pointer', ['pointer', 'uint']);
  const getNode = method('CIRCEXP.dll', '?GetNode@CiComponent@@', 'pointer', ['pointer', 'int']);

  for (const part of state.components) {
    if (args.stock_models) part.stock_model = parameterInfo({ref: part.id}, part).info[1] || '';
    const component = ciObject(ptr(part.id));
    const count = countPorts(component);
    const visible = new Set(part.pins.map(pin => pin.name));
    const pins = [];
    for (let i = 0; i < count; i++) {
      const port = getPort(component, i);
      if (port.isNull()) continue;
      const name = returnedString('CIRCEXP.dll', '?GetLocalName@CiElement@@', port);
      const shown = visible.has(name);
      const attributes = getAttribute(port, 5);
      if (attributes.isNull() || !/CiaCollString/.test(rtti(attributes).name)) continue;
      // In the pinned build these two fields back the physical pin table.
      const type = instanceString('CIRCEXP.dll', '?GetParam@CiaCollString@@', attributes, [8], ['int']).toLowerCase();
      if (!shown && type !== 'power' && type !== 'ground') continue;
      const number = instanceString('CIRCEXP.dll', '?GetParam@CiaCollString@@', attributes, [6], ['int']);
      if (shown) {
        const matches = part.pins.filter(pin => pin.name === name);
        if (matches.length === 1 && number) matches[0].physical_number = number;
        continue;
      }
      const node = getNode(component, i);
      const net = node.isNull() ? null : returnedString('CIRCEXP.dll', '?GetLocalName@CiElement@@', node) || null;
      pins.push({name, number: number || null, type, net});
    }
    if (pins.length) part.hidden_power_pins = pins;
  }
  return state;
};

editorHandlers.layoutWithPowerSymbols = () => {
  const {components: parts} = componentBounds();
  const powerSymbols = new Set(['VCC', 'VDD', 'VEE', 'VSS', 'GND', 'GROUND', 'DIGITAL_GROUND']);
  for (const part of parts) {
    if (part.pins.length !== 1) continue;
    const name = parameterInfo({ref: part.id}, part).info[1];
    if (powerSymbols.has(name)) part.power_symbol = true;
  }
  return {components: parts, wires: wires().wires, page: pageGeometry().bounds};
};

editorHandlers.branchState = () => {
  const state = circuitState();
  for (const wire of state.wires) wire.user_named = persistentWireLabel(wire.id) !== null;
  return state;
};

function uprightReflections(ref) {
  const part = component(ref);
  const determinant = ([a,b,c,d]) => a*d-b*c;
  const partDeterminant = determinant(part.transform);
  const changed = [];
  for (const label of componentLabels({ref: part.id}, part).labels) {
    if (!label.text || partDeterminant * determinant(label.transform) >= 0) continue;
    const graphic = method('Od101dll.dll','?GetGraphic@CODComponent@@QAEP','pointer',['pointer'])(ptr(label.id));
    method('Od101dll.dll','?Scale@CODGraphic@@','void',['pointer','float','float','float','float'])(graphic,1,-1,0,0);
    moveComponentLabel({ref: part.id, kind: label.kind, ...label.center});
    changed.push({ref: part.ref, kind: label.kind});
  }
  return changed;
}

editorHandlers.uprightLabels = ({refs}) => ({changed: refs.flatMap(uprightReflections)});

editorHandlers.moveForPlacement = args => movePreservingGeometry(args);

editorHandlers.discardWorkingDocument = ({path}) => {
  const active = project();
  if (projectPath(active.proj).toLowerCase() !== path.toLowerCase()) {
    throw new Error('The active document does not match the working copy path');
  }
  const projectCount = method('DrwEngine.dll','?GetProjectCount@CWorkSpace@@','uint',['pointer']);
  const before = projectCount(active.workspace);
  const modified = inspect().modified;
  const setModified = method('DrwEngine.dll','?SetAllModified@CProject@@','void',['pointer','uint8']);
  setModified(active.proj,0);
  method('DrwEngine.dll','?FileCloseProject@CWorkspaceContainer@@','int',['pointer','pointer','uint8'])(
    active.container,active.proj,0);
  if (projectCount(active.workspace) >= before) {
    if (modified) setModified(active.proj,1);
    throw new Error('Multisim did not close the requested working copy');
  }
  selectedProjectIndex = 0;
  selectedSheetId = null;
  cachedDiagram = null;
  objectHandles.clear();
  return {document_closed:true};
};

// Multisim stores both the sheet tri-state and a separate override on each pin.
function pinFlags(parts, args) {
  const stats = {symbol_names:{}, footprint_names:{}};
  let changed = false;
  for (const part of parts) {
    for (const child of listChildren(ptr(part.id))) {
      if (!/CIITPinSymbolComp/.test(rtti(child).name)) continue;
      for (const [key, field] of [['symbol_names','Name'],['footprint_names','Number']]) {
        const read = method('Od101dll.dll','?GetShow'+field+'User@CIITPinSymbolComp@@','uint16',['pointer']);
        let current = read(child);
        if (typeof args[key] === 'boolean' && current !== Number(args[key])) {
          method('Od101dll.dll','?SetShow'+field+'User@CIITPinSymbolComp@@','void',['pointer','int'])(child,Number(args[key]));
          current = read(child);
          if (current !== Number(args[key])) throw new Error('Pin override readback failed');
          changed = true;
        }
        stats[key][current] = (stats[key][current] || 0)+1;
      }
    }
  }
  return {stats,changed};
}

editorHandlers.pinDisplay = args => {
  const sheet = sheetDisplaySettings(args, {
    symbol_names: ['Show Pin Name'], footprint_names: ['Show Pin Number']
  });
  const pins = pinFlags(components().components,args);
  return {...sheet, changed:sheet.changed || pins.changed, pins:pins.stats};
};

function selectedGate(args) {
  if (args.gate_index === undefined) return 1;
  if (args.name !== '74LS00N' || ![1,2,3,4].includes(args.gate_index))
    throw new Error('Use gate_index 1..4 with 74LS00N');
  return args.gate_index;
}
function applyPinDefaults(c) {
  const settings = sheetDisplaySettings({},{
    symbol_names:['Show Pin Name'],footprint_names:['Show Pin Number']
  }).native_preferences;
  const options = {};
  if (settings['Show Pin Name'] === 1) options.symbol_names = true;
  if (settings['Show Pin Number'] === 1) options.footprint_names = true;
  if (Object.keys(options).length) pinFlags([c], options);
}

const gateToken = Symbol('validated LS00 section');
function packageName(args) {
  if (!args.package_ref) return '';
  const gate = selectedGate(args);
  const group = components().components.filter(c=>c.ref===args.package_ref);
  if (args.ref || !/^U[0-9]+$/.test(args.package_ref) || gate===1 || !group.length ||
      group.some(c=>!['74LS00N','74LS00'].includes(parameterInfo({ref:c.id}).info[1]) ||
        c.pins.some(p=>p.name.startsWith(String(gate)))))
    throw new Error('Select a free B/C/D gate in an existing 74LS00N package');
  return args.package_ref;
}
function joinGate(c,args) {
  if(c.ref!==args.package_ref)
    renameComponent({ref:c.id,new_ref:args.package_ref,section:gateToken});
  if(component(c.id).ref!==args.package_ref) throw new Error('Could not assign package');
  const label=componentLabels({ref:c.id}).labels.find(l=>l.kind==='reference');
  const unit=args.package_ref+'ABCD'[args.gate_index-1];
  method('Od101dll.dll','?SetTextNoUpdate@CODTextComp@@','void',['pointer','pointer'])(ptr(label.id),Memory.allocUtf16String(unit));
}
