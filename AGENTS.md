# M1-01 长期开发规则

1. 修改前阅读 docs/PROJECT_SPEC.md、docs/ARCHITECTURE.md 与 docs/INTEGRATION_STATUS.md。
2. 先理解现有代码和调用方，再实施最小改动。
3. 保留有效实现，整模块重写需有明确理由。
4. 变更公共接口前确认兼容性与迁移方案。
5. 修改 src/contracts.py 时检查全部依赖模块。
6. 新功能经 Application Service 暴露。
7. 新增业务逻辑必须有测试。
8. 数据库变更须兼容已有数据，并验证迁移。
9. 业务数据通过 Repository 动态查询。
10. 模型调用结果与失败状态须如实记录。
11. 修复测试时保留原有有效功能。
12. 每次完成任务后更新 docs/INTEGRATION_STATUS.md。
13. 修复缺陷后增加对应回归测试。
14. 发现架构问题先解释影响，再提出最小改动。
15. 保持模块化单体，依赖须有实际必要性。
