# Multisim circuit work

- Identify the deliverable, required part models, inputs, outputs, and verification method. Follow the user's circuit structure and textbook method. Use the simplest implementation with the specified stock Multisim parts. Prefer the Native master database or a verified stock part from an existing project. Run requested simulation on the actual deliverable and report any missing part or model that blocks verification.
- Use Native for schematic edits, layout inspection, interactive simulation, and supported numerical analyses. Reuse upstream edit batches and checks. Hand off to COM only for a required COM capability, cross-check, or explicit request.

## Placement and routing

- For a new drawing, place parts from their actual pin connections before routing. Order switches by destination pin, align repeated branches, and reserve space for shared trunks and labels. Keep supply leads short. Use `native_plan_sheet_layout` with `planned_nets` and `wire_planned_nets=true` to consider placement and routing together for unwired parts.
- Before fixing block positions, trace the main signal flow, the supply branches and feedback paths. Count the lines between blocks and leave room for their bends, spacing and labels. Put nearby control parts close to their loads. Leave a separate path for feedback when it would otherwise cross a group of forward signals.
- For an existing drawing, view the complete native schematic with `native_export_image` without `output_path`. Identify the affected parts or nets and what the correction should achieve. Lock parts the user wants in place. Keep the existing drawing when the available candidates leave it harder to read.
- When changing the logic of an existing block, record the new pin groups, including feedback and supplies. Keep neighboring parts fixed. Preview placement and routing together with `native_plan_sheet_layout`, using `replace_wire_ids` for obsolete wires and `planned_nets` with `wire_planned_nets=true` for new connections. Review the projected routes through the whole affected block before applying. If no candidate is acceptable, revise the placement or draft explicit routes before changing the working copy.

| What you see | What to try |
| --- | --- |
| An isolated detour or a short jog at an input or output | Try a straight run or one bend first, using the actual pin exit direction. Start with `native_plan_local_routing`. Include neighbors if another route constrains the edit. |
| Several wires turn around one part | Compare fixed placement with a small move and rerouting. Use `native_plan_local_placement` or `native_compare_placements`. Try an explicit pin-alignment candidate if the automatic moves miss it. |
| A row of inputs enters pins in a different order | Consider reordering or staggering the inputs before routing. Use `native_preview_ordered_wiring` to check the resulting corridor. Keep labels legible when changing orientation. |
| Parallel lines crowd the whole corridor | Spread the blocks or use more of the sheet. Leave two grid steps between long runs where the drawing permits it. Keep the fan-out compact close to dense pins. |
| Several branches of the same net repeat a run | Preview one shared trunk with `native_simplify_branches`. Use `native_plan_parallel_trunk` for aligned supply taps. Put each junction where the tap visibly leaves the trunk. |

- Compare the same region at the same scale. Treat ambiguous connections and lines through symbols or labels as defects. Compare clean crossings, parallel spacing, bends and length together. Accept a single clear orthogonal crossing when eliminating it would add a long detour. Check nearby unchanged wires and labels before picking a candidate.
- Apply the chosen plan on the same working copy. Use native junctions at visible branches. Component moves preserve connections and can retain old bends. For manual rerouting, use `route_wire` in `native_edit_batch` with the connector coordinates after the move. Deleting wires can remove orphaned junctions automatically. Refresh the native state before deleting any leftover junction. Use `repair_wire_geometry` when endpoints are misaligned.
- Keep short local signal paths visible. Use a real net label for a long connection when the task permits it and the label makes both endpoints easier to find. Verify hidden stock power pins against their assigned nets. When the assignment requires visible power wiring, use the actual supply pins and native wires.

### Examples from Multisim

- In the quiz buzzer, U4A sat below U3A and its return wiring overlapped a nearby run. Moving U4A to align its input with U3A's output straightened the forward path and cleared the overlap. Compare that kind of move with merely shifting the existing bends.
- In the traffic-light circuit, moving switch A shortened its wire but introduced a label collision. Retaining the switch position and moving the wire to a clearer track solved the spacing issue. Check the labels and neighboring nets when a routing score favors a shorter candidate.

## Diagnose and verify

- Before delivery, review the complete native drawing once at normal scale. Follow inputs to outputs, then inspect supply and feedback. Look for unnecessary bends, tight tracks, wires against symbols or labels, and junction dots away from branches. Use `native_check_layout` to focus the review. When inline images are unavailable, use the client's image viewer or report that visual review is pending.
- If a branch dot looks misplaced or a wire seems disconnected, check the intended pin grouping, the native wire endpoints and the actual electrical net. Check for coincident routes belonging to different nets, as well as a short stub or a real junction at the apparent contact. Change only the geometry when the electrical net is already correct. Use the netlist to investigate when native endpoints and the simulated circuit appear to disagree.
- If a circuit behaves incorrectly, distinguish a backend or document problem from a circuit fault. Use the exact symptom to choose the smallest reversible change on the working copy. For example, to test whether two inputs were accidentally tied together, choose cases where their levels differ. Compare the same observation before and after the change when the difference is needed to establish the cause.
- During layout iterations, inspect the drawing and check the affected pins against their original nets by component reference and pin name. Reuse the previous simulation result when the verified circuit's component parameters and pin-to-net assignments match. For a new circuit, an electrical change, or an explicit request for retesting, run the relevant simulation from the final saved file. Compare runs with the same stimuli, analysis settings and measurement points. Report missing evidence as unverified.
- Tie requested screenshots, waveforms, and test tables to the saved deliverable. Report the observed result and any unverified behavior. Use input combinations that cover relevant enable or inhibit states. In F5 mode, test the actual switches and indicators when interaction matters.

## Working copies and delivery

- Use one task-scoped temporary working copy for drafts, layout trials, and retries. Omit `output_path` with `native_open_copy` or `native_create_circuit` to use a gateway-managed file in the system temp directory. Preview in memory. Export comparison images into that temporary directory unless the user needs them as deliverables. Save one clearly named final project per requested circuit or method and keep its filename across revisions. Keep the delivery directory for final projects and requested files. Close disposable tabs with `native_close_copy(save_changes=false, discard_copy_path=...)`, remove files created solely for the task, and link the exact final files in the response. Confirm the active document before saving or handing it off, and preserve the original unless the user requests in-place changes.
- Keep fixtures, local configurations, and NI assets out of Git. Run the public unit suite with `python -m unittest discover -s tests -v`. Describe real Multisim checks separately from unit tests.

Workflow references include [Multisim MCP Skills](https://github.com/yxy050208/multisim-mcp-skills) and [Circuit Schematic Wiring & Simulation](https://github.com/WHITEWARM/circuit-schematic-wiring-simulation).
