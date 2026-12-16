# 合成校准与引用门禁

公开项目只提供合成回归，不包含工程审图记录。使用：

~~~bash
python tests/evaluate_calibration.py
python -m unittest discover -s tests -p test_calibration_guard.py
~~~

测试检查规则编号和完整版本的绑定、表号与正文的区别、多个必需规则引用、未验证或歧义时拒绝升级。结果不表示引用规范的现行有效性、适用性、工程真实准确率或合规。实际项目在授权设备上另取独立证据，不能用合成测试或单一案例代替专业复核。
