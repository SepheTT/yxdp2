import { PatientRecordPicker } from "@/components/chat/PatientRecordPicker";
import type { MaterialPickerProps } from "./workspace-ui";

export function WorkspaceRecordPicker({ onSelect, ...props }: MaterialPickerProps) {
  return <PatientRecordPicker {...props} mode="select_material" numberType="medical_record_no"
    title="选择试用病历" onSelect={value => onSelect({
      id: value.encounterId, revision: value.versionId, label: value.label,
    })} />;
}
