import { zodResolver } from "@hookform/resolvers/zod";
import { useEffect } from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";
import { Field } from "@/components/common/field";
import { FormDialog } from "@/components/common/form-dialog";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import type { KnowledgeBaseRecord } from "@/types";

const knowledgeBaseFormSchema = z.object({
  name: z
    .string()
    .trim()
    .min(1, "知识库名称不能为空")
    .max(200, "知识库名称不能超过 200 个字符"),
  description: z
    .string()
    .max(1000, "知识库说明不能超过 1000 个字符")
    .optional(),
});

export type KnowledgeBaseFormValues = z.infer<typeof knowledgeBaseFormSchema>;

type KnowledgeBaseFormDialogProps = {
  open: boolean;
  mode: "create" | "edit";
  record: KnowledgeBaseRecord | null;
  loading: boolean;
  onCancel: () => void;
  onSubmit: (values: KnowledgeBaseFormValues) => void | Promise<void>;
};

export function KnowledgeBaseFormDialog({
  open,
  mode,
  record,
  loading,
  onCancel,
  onSubmit,
}: KnowledgeBaseFormDialogProps) {
  const {
    formState: { errors },
    handleSubmit,
    register,
    reset,
  } = useForm<KnowledgeBaseFormValues>({
    resolver: zodResolver(knowledgeBaseFormSchema),
    defaultValues: {
      name: "",
      description: "",
    },
  });

  useEffect(() => {
    if (!open) return;

    reset({
      name: record?.name ?? "",
      description: record?.description ?? "",
    });
  }, [open, record, reset]);

  const handleFormSubmit = (values: KnowledgeBaseFormValues) => {
    return onSubmit({
      name: values.name.trim(),
      description: values.description?.trim() || undefined,
    });
  };

  return (
    <FormDialog
      open={open}
      title={mode === "create" ? "新建知识库" : "编辑知识库"}
      description="仅维护知识库的名称和说明。"
      loading={loading}
      submitText="保存"
      onCancel={onCancel}
      onSubmit={handleSubmit(handleFormSubmit)}
    >
      <div className="space-y-4">
        <Field
          label="知识库名称"
          htmlFor="knowledge-base-name"
          required
          error={errors.name?.message}
        >
          <Input
            id="knowledge-base-name"
            placeholder="请输入知识库名称"
            disabled={loading}
            autoComplete="off"
            {...register("name")}
          />
        </Field>
        <Field
          label="说明"
          htmlFor="knowledge-base-description"
          error={errors.description?.message}
          help="可选，用于说明知识库的用途。"
        >
          <Textarea
            id="knowledge-base-description"
            rows={4}
            placeholder="请输入知识库说明"
            disabled={loading}
            {...register("description")}
          />
        </Field>
      </div>
    </FormDialog>
  );
}
